"""Exercise an installed wheel with isolated imports outside the checkout."""

import json
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from importlib import metadata, resources, util
from pathlib import Path
from unittest.mock import Mock

from google.protobuf.json_format import Parse

from pythia_api.v1 import launch_pb2, market_pb2, platform_pb2, worker_pb2

BASELINE = json.loads(Path("baseline.json").read_bytes())
MARKET = json.loads(Path("market.json").read_bytes())
RPC = sys.argv.pop() == "grpc"


class InstalledContracts(unittest.TestCase):
    def test_distribution(self):
        self.assertEqual(metadata.version("pypythia-grpc"), "1.1.0")
        self.assertEqual(metadata.metadata("pypythia-grpc").get_all("Provides-Extra"), ["grpc"])
        requirements = metadata.requires("pypythia-grpc")
        self.assertIn("grpcio==1.86.1 ; extra == 'grpc'", requirements)
        self.assertIsNone(util.find_spec("grpc_tools"))
        self.assertEqual(util.find_spec("grpc") is not None, RPC)
        self.assertTrue(Path(worker_pb2.__file__).is_relative_to(sys.prefix))

    def test_resource_extraction(self):
        package = resources.files("pythia_api")
        for name, digest in (BASELINE["resources"] | MARKET["resources"]).items():
            data = package.joinpath(name).read_bytes()
            self.assertEqual(sha256(data).hexdigest(), digest)
            target = Path(name)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)

    def test_descriptors(self):
        actual = {}
        for module in (launch_pb2, platform_pb2, worker_pb2):
            descriptor = module.DESCRIPTOR
            actual[descriptor.name] = sha256(descriptor.serialized_pb).hexdigest()
        self.assertEqual(actual, BASELINE["descriptors"])
        new = market_pb2.DESCRIPTOR
        self.assertEqual({new.name: sha256(new.serialized_pb).hexdigest()}, MARKET["descriptors"])

    def test_legacy_package_unchanged(self):
        # Recreate the 1.0.0 package fingerprint using only installed files.
        paths = {"pythia_api/__init__.py", "pythia_api/v1/__init__.py"}
        paths.update("pythia_api/" + name for name in BASELINE["resources"])
        for schema in BASELINE["descriptors"]:
            for suffix in ("_pb2.py", "_pb2.pyi", "_pb2_grpc.py"):
                paths.add(schema.removesuffix(".proto") + suffix)
        digest = sha256()
        package = metadata.distribution("pypythia-grpc")
        for name in sorted(paths):
            data = package.locate_file(name).read_bytes()
            digest.update(name.encode() + b"\0" + sha256(data).digest())
        self.assertEqual(digest.hexdigest(), MARKET["legacy_package"])

    def test_fixtures(self):
        fixtures = resources.files("pythia_api").joinpath("contracts", "fixtures")
        health = Parse(fixtures.joinpath("health-mixed.json").read_bytes(), platform_pb2.Health())
        page = Parse(
            fixtures.joinpath("runtime-events.json").read_bytes(), platform_pb2.RuntimeEventPage()
        )
        for name, msg in (("health-mixed.json", health), ("runtime-events.json", page)):
            wire = msg.SerializeToString(deterministic=True)
            self.assertEqual(sha256(wire).hexdigest(), BASELINE["wire"][name])
            self.assertEqual(type(msg).FromString(wire), msg)
        self.assertTrue(health.resources.machine.HasField("memory_used_bytes"))
        self.assertFalse(health.resources.job.HasField("memory_used_bytes"))
        self.assertEqual(page.next.sequence, 9007199254740994)

    def test_worker(self):
        result = worker_pb2.Result(row_count=2**64 - 1, checksum=0)
        reply = worker_pb2.Reply(result=result)
        decoded = worker_pb2.Reply.FromString(reply.SerializeToString())
        self.assertEqual(decoded.WhichOneof("outcome"), "result")
        self.assertTrue(decoded.result.HasField("checksum"))
        self.assertEqual(decoded.result.row_count, 2**64 - 1)

    def test_rpc_boundary(self):
        if not RPC:
            with self.assertRaises(ModuleNotFoundError) as error:
                __import__("pythia_api.v1.platform_pb2_grpc")
            self.assertEqual(error.exception.name, "grpc")
            return
        from pythia_api.v1 import platform_pb2_grpc as api

        channel = Mock()
        api.PlatformStub(channel)
        api.ProviderStub(channel)
        api.ProviderGatewayStub(channel)
        methods = {c.args[0]: c.kwargs for c in channel.unary_unary.call_args_list}
        self.assertEqual(len(methods), 7)
        codec = methods["/pythia.v1.Platform/GetRuntimeEvents"]
        page = platform_pb2.RuntimeEventPage(has_more=True)
        self.assertEqual(codec["response_deserializer"](page.SerializeToString()), page)

        import grpc

        class Example(api.PlatformServicer):
            def GetRuntimeEvents(self, request, context):
                return page

        with ThreadPoolExecutor(max_workers=1) as pool:
            server = grpc.server(pool)
            api.add_PlatformServicer_to_server(Example(), server)
            port = server.add_insecure_port("127.0.0.1:0")
            server.start()
            try:
                with grpc.insecure_channel(f"127.0.0.1:{port}") as client:
                    request = platform_pb2.RuntimeEventRequest()
                    self.assertEqual(
                        api.PlatformStub(client).GetRuntimeEvents(request, timeout=5), page
                    )
            finally:
                server.stop(0).wait(timeout=5)


if __name__ == "__main__":
    unittest.main()
