"""Conformance examples for the installed market schema. No production host or files."""

import json
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from importlib import resources
from pathlib import Path
from threading import Event

from google.protobuf.json_format import ParseDict

from pythia_api.v1 import market_pb2 as pb

RPC = sys.argv.pop() == "grpc"
FIXTURE = resources.files("pythia_api").joinpath("contracts/fixtures/market-reads.json")
CASES = json.loads(FIXTURE.read_bytes())
SIX = [pb.WEEK_1, pb.DAY_1, pb.HOUR_4, pb.HOUR_1, pb.MINUTE_15, pb.MINUTE_5]


def pair(case, request, response):
    return ParseDict(case["request"], request()), ParseDict(case["response"], response())


def read(name):
    return pair(CASES["reads"][name], pb.ReadBarsRequest, pb.BarPage)


def position(cursor):
    if not cursor.HasField("available_utc_us") or not cursor.HasField("source_sequence"):
        raise ValueError("Incomplete replay cursor")
    return cursor.available_utc_us, cursor.source_sequence


def request_error(request, issued=None):
    # A small contract oracle for this one synthetic snapshot, with no storage or pricing.
    page, query = request.page, request.query
    clocks = query.timeframes
    bounds = query.range
    try:
        position(query.cursor)
    except ValueError:
        return "INVALID_ARGUMENT"
    if (
        not page.request_id
        or not 1 <= page.limit <= 256
        or len(page.continuation) > 256
        or not query.key.instrument
        or not query.key.version
        or not query.policy_revision
        or not bounds.HasField("start_utc_us")
        or not bounds.HasField("end_utc_us")
        or bounds.start_utc_us >= bounds.end_utc_us
        or not 1 <= len(clocks) <= 6
        or len(set(clocks)) != len(clocks)
        or not set(clocks) <= set(SIX)
    ):
        return "INVALID_ARGUMENT"
    # The fixture has one permitted interval for every version. Resolve scope first,
    # even for an unknown key or a conflicting retry.
    catalog = ParseDict(CASES["catalog"]["response"], pb.DatasetPage())
    entry = catalog.entries[0]
    if (
        bounds.start_utc_us < entry.development.start_utc_us
        or bounds.end_utc_us > entry.development.end_utc_us
    ):
        return "PERMISSION_DENIED"
    if query.policy_revision != catalog.page.policy_revision:
        return "FAILED_PRECONDITION"
    if issued:
        first, reply = issued
        if (
            page.request_id != first.page.request_id
            or page.limit != first.page.limit
            or query != first.query
            or (page.continuation and page.continuation != reply.page.next)
        ):
            return "FAILED_PRECONDITION"
    elif page.continuation:
        return "FAILED_PRECONDITION"
    if query.key != entry.key:
        return "NOT_FOUND"
    return None


class MarketContracts(unittest.TestCase):
    def test_deterministic_wire_and_extracted_resource(self):
        self.assertEqual(
            Path("contracts/fixtures/market-reads.json").read_bytes(), FIXTURE.read_bytes()
        )
        wire = sha256()
        messages = [
            *pair(CASES["catalog"], pb.ListDatasetsRequest, pb.DatasetPage),
            *pair(CASES["quality"], pb.InspectQualityRequest, pb.QualityPage),
        ]
        for name in sorted(CASES["reads"]):
            messages.extend(read(name))
        for _, example in sorted(CASES["errors"].items()):
            messages.append(ParseDict(example["request"], pb.ReadBarsRequest()))
        for message in messages:
            data = message.SerializeToString(deterministic=True)
            self.assertEqual(type(message).FromString(data), message)
            wire.update(len(data).to_bytes(4, "big") + data)
        self.assertEqual(wire.hexdigest(), json.loads(Path("market.json").read_bytes())["wire"])

    def test_inspection_is_separate(self):
        _, catalog = pair(CASES["catalog"], pb.ListDatasetsRequest, pb.DatasetPage)
        request, report = pair(CASES["quality"], pb.InspectQualityRequest, pb.QualityPage)
        self.assertEqual(catalog.entries[0].key, report.key)
        self.assertEqual(request.key, report.key)
        self.assertEqual(request.range, report.range)
        self.assertEqual(report.page.policy_revision, catalog.page.policy_revision)
        (month,) = report.months
        self.assertEqual(
            (month.rows, month.repeated_timestamps, month.identical_duplicates), (5, 2, 1)
        )
        self.assertEqual((month.tied_groups, month.differing_price_groups), (1, 1))
        self.assertFalse(month.volume_available)
        self.assertNotIn("months", pb.BarPage.DESCRIPTOR.fields_by_name)

    def test_snapshot_invariants(self):
        for name in CASES["reads"]:
            with self.subTest(name=name):
                request, page = read(name)
                prior = read("page1") if request.page.continuation else None
                self.assertIsNone(request_error(request, prior))
                self.assertEqual(page.query, request.query)
                self.assertEqual(page.page.request, request.page)
                self.assertEqual(page.page.policy_revision, request.query.policy_revision)
                self.assertTrue(page.page.snapshot_id)
                self.assertTrue(page.HasField("price_scale"))
                self.assertEqual([s.timeframe for s in page.series], list(request.query.timeframes))
                cursor = position(page.cursor)
                if request.query.advance_one_quote:
                    self.assertGreater(cursor, position(request.query.cursor))
                else:
                    self.assertEqual(page.cursor, request.query.cursor)
                for series in page.series:
                    self.assertLessEqual(len(series.bars) + len(series.gaps), request.page.limit)
                    for bar in series.bars:
                        self.assertLessEqual(position(bar.available), cursor)
                        self.assertLess(bar.interval.start_utc_us, bar.interval.end_utc_us)
                        if bar.status == pb.MarketBar.FINAL:
                            self.assertLessEqual(
                                bar.interval.end_utc_us, bar.available.available_utc_us
                            )
                        for values in (bar.bid, bar.ask, bar.spread):
                            self.assertEqual(len(values.ListFields()), 4)
                    for gap in series.gaps:
                        self.assertLessEqual(position(gap.known_at), cursor)
                        self.assertLessEqual(gap.range.end_utc_us, gap.known_at.available_utc_us)

    def test_equal_times_and_all_six_clocks(self):
        pages = [read(name)[1] for name in ("first", "step", "duplicate")]
        self.assertEqual(
            [position(p.cursor) for p in pages], [(1704664801000000, 2**53 + n) for n in range(3)]
        )
        bars = [p.series[0].bars[0] for p in pages]
        self.assertEqual([b.quote_count for b in bars], [1, 2, 3])
        self.assertEqual([b.bid.close for b in bars], [100000, 100010, 100010])
        self.assertEqual([b.spread.close for b in bars], [2, 1, 1])
        self.assertEqual(bars[2].spread.high, 2)
        _, six = read("six")
        self.assertEqual(list(six.query.timeframes), SIX)
        for series, seconds in zip(six.series, [432000, 86400, 14400, 3600, 900, 300], strict=True):
            (bar,) = series.bars
            self.assertEqual(bar.interval.end_utc_us - bar.interval.start_utc_us, seconds * 1000000)
            self.assertEqual(bar.status, pb.MarketBar.DEVELOPING)
            self.assertEqual(
                (bar.bid, bar.ask, bar.spread), (bars[2].bid, bars[2].ask, bars[2].spread)
            )

    def test_delayed_close_and_gaps(self):
        early, late = (read(key)[1] for key in ("delayed", "final"))
        forming, final = (p.series[0].bars[0] for p in (early, late))
        self.assertEqual(early.cursor.available_utc_us, forming.interval.end_utc_us)
        self.assertEqual(forming.status, pb.MarketBar.DEVELOPING)
        self.assertEqual(final.status, pb.MarketBar.FINAL)
        self.assertLess(position(early.cursor), position(final.available))
        self.assertEqual(late.cursor, final.available)
        _, empty = read("empty")
        (series,) = empty.series
        self.assertEqual(series.coverage, pb.BarSeries.EMPTY)
        self.assertFalse(series.bars)
        self.assertEqual(series.gaps[0].reason, pb.MarketGap.NO_OBSERVATIONS)

    def test_page_binding_and_stale_retries(self):
        _, first = read("page1")
        request, second = read("page2")
        self.assertEqual(first.page.next, request.page.continuation)
        self.assertFalse(second.page.next)
        self.assertEqual(first.page.snapshot_id, second.page.snapshot_id)
        self.assertEqual(first.cursor, second.cursor)
        self.assertEqual(first.series[0].bars[1].spread.open, 0)
        for path, value in [
            ("page.request_id", "other"),
            ("page.limit", 1),
            ("page.continuation", b"stale"),
            ("query.key.version", "other"),
            ("query.key.instrument", "USDJPY"),
            ("query.range.start_utc_us", request.query.range.start_utc_us + 1),
            ("query.range.end_utc_us", request.query.range.end_utc_us + 1),
            ("query.cursor.available_utc_us", request.query.cursor.available_utc_us + 1),
            ("query.cursor.source_sequence", 1),
            ("query.advance_one_quote", True),
            ("query.policy_revision", "other"),
        ]:
            with self.subTest(path=path):
                changed = read("page2")[0]
                names = path.split(".")
                obj = changed
                for field in names[:-1]:
                    obj = getattr(obj, field)
                setattr(obj, names[-1], value)
                self.assertEqual(request_error(changed, read("page1")), "FAILED_PRECONDITION")
        request.query.timeframes.append(pb.HOUR_1)
        self.assertEqual(request_error(request, read("page1")), "FAILED_PRECONDITION")

    def test_bad_shapes_and_explicit_zero(self):
        for limit in (0, 257):
            request = read("first")[0]
            request.page.limit = limit
            self.assertEqual(request_error(request), "INVALID_ARGUMENT")
        for clocks in ([], [0], [99], [pb.HOUR_1] * 2, [*SIX, pb.WEEK_1]):
            request = read("first")[0]
            request.query.timeframes[:] = clocks
            self.assertEqual(request_error(request), "INVALID_ARGUMENT")
        request = read("first")[0]
        request.query.cursor.ClearField("source_sequence")
        self.assertEqual(request_error(request), "INVALID_ARGUMENT")
        request.query.cursor.source_sequence = 0
        self.assertIsNone(request_error(request))

    def test_rpc_is_optional(self):
        if RPC:
            from pythia_api.v1 import market_pb2_grpc

            self.assertTrue(market_pb2_grpc.MarketDataStub)
        else:
            with self.assertRaises(ModuleNotFoundError) as error:
                __import__("pythia_api.v1.market_pb2_grpc")
            self.assertEqual(error.exception.name, "grpc")


@unittest.skipUnless(RPC, "requires the grpc extra")
class MarketRpc(unittest.TestCase):
    def setUp(self):
        import grpc

        from pythia_api.v1 import market_pb2_grpc as api

        self.started = started = Event()
        self.cancelled = cancelled = Event()
        catalog = pair(CASES["catalog"], pb.ListDatasetsRequest, pb.DatasetPage)
        quality = pair(CASES["quality"], pb.InspectQualityRequest, pb.QualityPage)
        successes = [read(name) for name in CASES["reads"]]
        issued = {}

        class FixtureService(api.MarketDataServicer):
            def ListDatasets(self, request, context):
                if request == catalog[0]:
                    return catalog[1]
                context.abort(grpc.StatusCode.INVALID_ARGUMENT, "")

            def InspectQuality(self, request, context):
                if request == quality[0]:
                    return quality[1]
                context.abort(grpc.StatusCode.PERMISSION_DENIED, "")

            def ReadBars(self, request, context):
                if error := request_error(request, issued.get(request.page.request_id)):
                    context.abort(grpc.StatusCode[error], "")
                if request.page.request_id == "cancel":
                    context.add_callback(cancelled.set)
                    started.set()
                    cancelled.wait(timeout=5)
                    context.abort(grpc.StatusCode.CANCELLED, "")
                for sample, response in successes:
                    if sample == request:
                        issued.setdefault(request.page.request_id, (sample, response))
                        return response
                context.abort(grpc.StatusCode.INVALID_ARGUMENT, "")

        pool = ThreadPoolExecutor(max_workers=2)
        self.addCleanup(pool.shutdown)
        server = grpc.server(pool)
        api.add_MarketDataServicer_to_server(FixtureService(), server)
        port = server.add_insecure_port("127.0.0.1:0")
        server.start()
        self.addCleanup(lambda: server.stop(0).wait(timeout=5))
        client = grpc.insecure_channel(f"127.0.0.1:{port}")
        self.addCleanup(client.close)
        self.stub = api.MarketDataStub(client)

    def test_round_trips_and_retry(self):
        query, catalog = pair(CASES["catalog"], pb.ListDatasetsRequest, pb.DatasetPage)
        self.assertEqual(self.stub.ListDatasets(query, timeout=5), catalog)
        query, report = pair(CASES["quality"], pb.InspectQualityRequest, pb.QualityPage)
        self.assertEqual(self.stub.InspectQuality(query, timeout=5), report)
        for name in [*CASES["reads"], "page2", "step"]:
            request, response = read(name)
            self.assertEqual(self.stub.ReadBars(request, timeout=5), response)

    def test_token_requires_a_preceding_snapshot(self):
        import grpc

        with self.assertRaises(grpc.RpcError) as raised:
            self.stub.ReadBars(read("page2")[0], timeout=5)
        self.assertEqual(raised.exception.code(), grpc.StatusCode.FAILED_PRECONDITION)

    def test_status_only_errors(self):
        import grpc

        for name, case in CASES["errors"].items():
            with self.subTest(name=name):
                if "after" in case:
                    prior, reply = read(case["after"])
                    self.assertEqual(self.stub.ReadBars(prior, timeout=5), reply)
                request = ParseDict(case["request"], pb.ReadBarsRequest())
                with self.assertRaises(grpc.RpcError) as raised:
                    self.stub.ReadBars(request, timeout=5)
                self.assertEqual(raised.exception.code(), grpc.StatusCode[case["status"]])
                self.assertFalse(raised.exception.details())
                self.assertFalse(raised.exception.initial_metadata())
                self.assertFalse(raised.exception.trailing_metadata())

    def test_superseded_rpc_cancels_without_disturbing_another_read(self):
        import grpc

        slow = read("first")[0]
        slow.page.request_id = "cancel"
        pending = self.stub.ReadBars.future(slow, timeout=8)
        self.assertTrue(self.started.wait(timeout=3))
        request, response = read("six")
        self.assertEqual(self.stub.ReadBars(request, timeout=3), response)
        self.assertTrue(pending.cancel())
        with self.assertRaises(grpc.FutureCancelledError):
            pending.result(timeout=3)
        self.assertTrue(self.cancelled.wait(timeout=3))


if __name__ == "__main__":
    unittest.main()
