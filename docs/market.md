# Synchronized market reads in 1.1.0

The [market schema](../contracts/proto/pythia_api/v1/market.proto) defines an
optional backend service. Clients look for `market_snapshot_v1` in
`Health.features`. If absent, or if the service returns `UNIMPLEMENTED`,
leave Markets unavailable. Health, diagnostics and event polling continue.
Use the existing authenticated host channel and bind `x-pythia-launch` to
the observed launch on every call. Research workers receive no chart traffic.

This package defines messages and test vectors. A consumer must implement
the checks below. A protobuf decoder alone accepts many invalid requests.

## Choose data for one window

1. `ListDatasets` returns a bounded, price-free selection of immutable version,
   instrument and authorized development range. Each entry covers one
   contiguous range. The scale, session calendar with IANA revision, and
   availability rule belong to that version. A change creates a new version.
   Treat the policy revision in the response as a prerequisite for later reads.
2. `ReadBars` specifies the exact key, revision, half-open UTC range, inclusive
   cursor and one to six distinct clocks in display order. Use one logical
   request per window. Do not substitute another version or dispatch an RPC
   for each chart. A newly published version cannot retarget an existing read.
3. `InspectQuality` is a separate, authorized inspection of the selected
   period. Its price-free source-month summaries can include later findings.
   Never use them for replay, axis bounds, labels or legends. Clip each month
   to the permitted request and count only that slice. Count tied groups,
   rows after the first per timestamp, exact duplicate rows after the first,
   and groups with differing prices separately. Count backward steps in
   source order. Missing months and approved exclusions have no inferred
   quotes. Zero-only volume is unavailable.

Before a file, cache or continuation lookup can yield data, authenticate
and authorize the entire request, including all contributing intervals,
warm-up, scale inputs and the search for a step. Recheck permissions on
every page. Never use a stored weekly bar across an access boundary. Refuse
the whole read if any contribution falls outside development. A successful
development read needs no permanent access event or secondary disk.

## Time, gaps and prices

Use Unix microseconds in UTC. Both endpoints must be present and start must
precede end. Both cursor fields must be present, including explicit zero.
Keep 64-bit values as exact integers or decimal strings through the WebView.
Source times use fixed UTC−05:00 all year. Under
`histdata-recorded-time-v1` availability equals the recorded instant.
A whole second carries no evidence of a fraction. Assign a stable sequence
by manifest and original row order within the version and instrument,
including identical rows. Compare availability first, then sequence.

For an ordinary read the effective cursor equals the supplied cursor.
Only `advance_one_quote` permits moving to the first strictly later eligible
position within the authorized query range. Return that position on every
page. Retrying a step with its original inputs returns the same position.
A normal reply never advertises a future quote or next tick time.

Return bars intersecting the requested range. Retain the full calendar
interval of each such bar and check all its inputs. Intervals include the
start and exclude the end. Use the versioned New York calendar, with the
week opening Sunday at 17:00 and closing Friday at 17:00. Days start at
17:00 local time. Anchor 4H, 1H, 15m and 5m to that trading day.
A known calendar endpoint may be later than the cursor.

- A developing bar uses only eligible quotes through the effective cursor.
  Its availability is the latest included position. It can remain developing
  after close if final delivery is late. Never disclose a future ready time.
- A stored final bar requires both close and readiness. Its availability
  is the maximum of the exclusive end at sequence zero, all contributing
  positions and any delayed delivery. At equality it becomes visible.
- Each bar contains at least one quote. Supply every OHLC component,
  including explicit zeroes. Interpret each integer in units of
  `10^(-price_scale)`, with the scale present even for zero. Compute bid
  and ask separately. Aggregate the spread of each quote so that highs
  and lows always come from actual simultaneous values.
- Coverage describes the entire visible query for one clock and stays
  constant across pages. Use `EMPTY` for no bars, `PARTIAL` for bars with
  missing observations or exclusions, and `OBSERVED` otherwise. Scheduled
  closures alone do not imply a defect. Emit gaps only when known. Clip
  each gap to elapsed, authorized time. Do not reveal the future end of a
  gap, connect observations across a hole or manufacture a candle.

## Pages, retries and cancellation

Use a fresh opaque request ID for each independent read or seek. Keep it
unchanged for every page and retry. Identifiers are nonempty and at most
128 UTF-8 bytes. Instruments are six uppercase ASCII letters. An explicit
dataset version always identifies immutable content.

- Use a limit from 1 through 256. For a catalog or inspection it counts
  entries. For bars it counts bars and gaps **combined per clock**. These
  are wire ceilings. Deployment performance targets are measured separately.
- Order the catalog by instrument, version and development start. Order
  source months by start. For each clock merge bars and gaps by start
  (bar first on ties) before paging, then place each kind in its own
  ordered list. Include every requested clock on every page, even if
  exhausted. Return a next token only for additional visible entries.
  Keep each response within 1 MiB. Reject oversized inputs or rows.
- Omit the first continuation. Later calls repeat all original parameters
  and supply exactly the opaque next token (at most 256 bytes). Bind each
  token to its page position, authenticated caller, launch, method, request
  ID, snapshot ID, policy revision, limit and all selection fields. Include
  clock order, input cursor, step flag and resolved cursor for bars. Recheck
  the token and revision before returning cached data. An expired snapshot
  requires a new read from the explicit version. Never append a fresh
  snapshot to earlier pages.
- Verify the echoed request, key, range, cursor, clock order, scale, revision
  and snapshot identity before accepting pages. Assemble a whole read before
  displaying it. Ignore duplicates and abandon inconsistent or late pages.
  A new seek cancels the old RPC through gRPC cancellation. Stop further
  work and discard uncommitted results. Deadlines and cancellations apply
  only to that read.

| Condition | gRPC status |
| --- | --- |
| Invalid shape, missing required value, repeated or unknown clock, invalid limit or range | `INVALID_ARGUMENT` |
| Invalid credentials | `UNAUTHENTICATED` |
| Forbidden contribution or indeterminate authorization | `PERMISSION_DENIED` |
| Unknown version within authorized scope, or no eligible step | `NOT_FOUND` |
| Changed launch, expired token, conflicting retry or stale policy | `FAILED_PRECONDITION` |
| Response cannot fit within the limit | `RESOURCE_EXHAUSTED` |
| Caller cancelled or deadline elapsed | `CANCELLED` or `DEADLINE_EXCEEDED` |

Failures have no response body. A denial carries no prices, coverage,
counts, suggested ranges, tokens or other hints in details or metadata.
Determine permitted scope before resolving a version or reporting a retry
conflict. Unknown and known versions must produce the same denial outside
that scope. An authorized empty series
is a successful response.

## Synthetic vectors

[market-reads.json](../contracts/fixtures/market-reads.json) pairs each
request with its expected response or status. In error cases, run the named
`after` read successfully before sending the conflicting input. The first three positions
share one second, beginning at sequence 2⁵³. The second changes prices
and the third repeats it exactly. All six clocks start together on
Sunday 2024-01-07 at 22:00 UTC. The first five-minute bar finalizes one
microsecond after close. A quote at the boundary starts the next bar with
zero spread. The third interval is empty. Paging includes its gap only
once that gap is known. The short IDs and opaque token are synthetic.
