"""Compare Flask test-client overhead; no sockets, storage, or GTN app import."""

import argparse
import platform
from importlib.metadata import version
from statistics import median
from time import perf_counter_ns

from flask import Flask, Response

from gtn.transport.http_timing import install_http_timing


_MATCHED = "/api/maintenance/notice"
_OTHER = "/baseline"


def _client(enabled):
    app = Flask(__name__)
    if enabled is not None:
        install_http_timing(app, enabled=enabled)

    def notice():
        return Response('{"active":false}', mimetype="application/json", headers={"Cache-Control": "no-store"})

    app.add_url_rule(_MATCHED, "api_maintenance_notice", notice)
    app.add_url_rule(_OTHER, "other", notice)
    return app.test_client()


def _percentiles(samples):
    values = sorted(samples)
    return [values[(len(values) * p + 99) // 100 - 1] / 1_000 for p in (50, 95, 99)]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--samples", type=int, default=1000, help="per route+mode per round")
    parser.add_argument("--rounds", type=int, default=10, help="rounds, each rotates mode order")
    args = parser.parse_args()
    if args.samples < 1 or args.rounds < 1:
        parser.error("samples and rounds must be positive")

    bare, off, on = _client(None), _client(False), _client(True)
    cases = [
        ("bare/matched", bare, _MATCHED),
        ("off/matched", off, _MATCHED),
        ("on/matched", on, _MATCHED),
        ("bare/other", bare, _OTHER),
        ("on/other", on, _OTHER),
    ]
    samples = {name: [] for name, _, _ in cases}
    for name, client, path in cases:
        for _ in range(200):
            response = client.get(path, buffered=True)
            assert response.status_code == 200
            assert ("Server-Timing" in response.headers) == (name == "on/matched")

    for round_no in range(args.rounds):
        start = round_no % len(cases)
        for name, client, path in cases[start:] + cases[:start]:
            batch = []
            get = client.get
            for _ in range(args.samples):
                begin = perf_counter_ns()
                response = get(path, buffered=True)
                batch.append(perf_counter_ns() - begin)
                assert response.status_code == 200
            samples[name].append(batch)

    print(f"{platform.platform()} | {platform.processor()} | Python {platform.python_version()} "
          f"Flask {version('flask')} Werkzeug {version('werkzeug')}")
    print(f"{args.samples} requests / case / round x {args.rounds} rounds; 200 warmup requests / case")
    print("In-process client request wall time, us/request (nearest rank):")
    for name, batches in samples.items():
        p50, p95, p99 = _percentiles([sample for batch in batches for sample in batch])
        print(f"{name:>13}: p50={p50:.2f} p95={p95:.2f} p99={p99:.2f}")
    print("Paired per-round median deltas, us/request (median [min, max]):")
    for changed, base in (("off/matched", "bare/matched"), ("on/matched", "bare/matched"), ("on/other", "bare/other")):
        deltas = [(median(x) - median(y)) / 1_000 for x, y in zip(samples[changed], samples[base], strict=True)]
        print(f"{changed:>13} - {base:<12}: {median(deltas):+.2f} [{min(deltas):+.2f}, {max(deltas):+.2f}]")


if __name__ == "__main__":
    main()
