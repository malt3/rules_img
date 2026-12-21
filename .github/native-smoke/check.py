"""Verify the published pair independently of the fork's own Bazel workspace."""

import base64
import hashlib
import io
import json
import os
from pathlib import Path
import platform
import re
import subprocess
import tarfile
import tempfile
import time
import urllib.request

REGISTRY = "https://malt3.github.io/registry"
PINS = {
    "rules_runfiles_group": (
        "99.0.0-dev.20261221.3.89a3ca3",
        "89a3ca38f34931e96ff682aaab84ca6034710d32",
        "641489ba2315063ed1b5e49956744430f83fb83e",
        "sha256-gfnRR9+/SG3uvEC5bzuIDIFLebwf9fYGjZbf90Y9p3E=",
    ),
    "rules_img": (
        "99.0.0-dev.20261221.2.6290922",
        "629092239b9e6be12635b148581a59cb8c01bcd8",
        "26f51833e09040d48a1ca7ac3a32b55b77fc7f9f",
        "sha256-WcMqLBChNGag+xfAHX1pOnpX9Qxs/xcltOMpX4LpGuQ=",
    ),
}
BAZEL = {
    ("macOS", "X64"): ("darwin-x86_64", "091ff8dd8ccda4cb0bd79af66b353d47d4f5d36de507fe0ac94c99ea918c17b3"),
    ("macOS", "ARM64"): ("darwin-arm64", "5bcb76f9e94651f1eeec72243a69b03b4cd589c104611c583a59d4abbf9ea15a"),
    ("Windows", "X64"): ("windows-x86_64.exe", "9047d4453819a4215b7f95f97f38d084fc199a62dc961bce2244a4b0c975304b"),
}


def fetch(url):
    for attempt in range(3):
        try:
            with urllib.request.urlopen(url, timeout=40) as response:
                return response.read()
        except OSError:
            if attempt == 2:
                raise
            time.sleep(3)


def verify_sources():
    hashes = {}
    files = {}
    deps = []
    for name, (version, revision, archive_commit, sri) in PINS.items():
        prefix = f"{name}-{version}"
        base = f"{REGISTRY}/modules/{name}/{version}/"
        assert fetch(base + "revision.txt").decode().strip() == revision
        desc = fetch(base + "source.json")
        module = fetch(base + "MODULE.bazel")
        for path, data in [("source.json", desc), ("MODULE.bazel", module)]:
            hashes[base + path] = hashlib.sha256(data).hexdigest()
        url = f"https://raw.githubusercontent.com/malt3/registry/{archive_commit}/archives/{prefix}.tar.gz"
        assert json.loads(desc) == {"url": url, "strip_prefix": prefix, "integrity": sri}
        data = fetch(url)
        assert "sha256-" + base64.b64encode(hashlib.sha256(data).digest()).decode() == sri
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tar:
            files[name] = {}
            for member in tar:
                assert member.isfile() and member.name.startswith(prefix + "/")
                rel = member.name[len(prefix) + 1:]
                assert ".." not in Path(rel).parts and not Path(rel).is_absolute()
                files[name][rel] = tar.extractfile(member).read()
        assert files[name]["MODULE.bazel"] == module
        deps.append(f'bazel_dep(name = "{name}", version = "{version}")')
        print("Verified", name, version, revision, sri)
    Path("MODULE.bazel").write_text('module(name = "native_smoke")\n' + "\n".join(deps) + "\n")
    Path(".bazelrc").write_text(f"common --registry={REGISTRY}\ncommon --registry=https://bcr.bazel.build\n")
    # The original test package also loads private Python dev-only dependencies.
    # Copy just the weighted fixture and qualify its two public loads.
    test = files["rules_runfiles_group"]["runfiles_group/private/tests/edges/weights.bzl"]
    assert test.count(b'load("//runfiles_group:') == 2
    Path("weights.bzl").write_bytes(test.replace(b'load("//runfiles_group:', b'load("@rules_runfiles_group//runfiles_group:'))
    return hashes, files


def inspect_layers(bin_dir, execroot):
    report = json.loads((bin_dir / "bundle.runfiles_groups.json").read_bytes())
    groups, layers = report["groups"], report["layers"]
    print("Plan", [(g["display_name"], g["layer_index"]) for g in groups])
    assert len(groups) == 3 and len(layers) == 2
    assert groups[0]["display_name"] == "native#empty" and groups[0]["layer_index"] is None
    payloads = []
    for i, layer in enumerate(layers):
        group = groups[layer["group_index"]]
        assert group["layer_index"] == i
        with tarfile.open(execroot / layer["archive"]) as tar:
            for f in tar:
                if f.name.endswith("/payload.txt"):
                    payloads.append((group["display_name"], f.name.lstrip("./"), tar.extractfile(f).read()))
    assert payloads == [("native#data", "app.runfiles/_main/payload.txt", b"frozen payload\n")], payloads
    print("PASS: three planned groups, two archives, one correctly attributed payload")


def main():
    here = Path(__file__).resolve().parent
    system, arch = os.environ["RUNNER_OS"], os.environ["RUNNER_ARCH"]
    print("Runner", system, arch, platform.platform(), platform.machine(), os.environ["GITHUB_SHA"])
    suffix, sha = BAZEL[system, arch]
    work = Path(tempfile.mkdtemp(dir=os.environ["RUNNER_TEMP"]))
    os.chdir(work)
    Path("BUILD.bazel").write_bytes((here / "consumer.BUILD").read_bytes())
    Path("fixture.bzl").write_bytes((here / "fixture.bzl").read_bytes())
    hashes, files = verify_sources()
    exe = work / ("bazel.exe" if system == "Windows" else "bazel")
    data = fetch(f"https://releases.bazel.build/9.3.3/release/bazel-9.3.3-{suffix}")
    assert hashlib.sha256(data).hexdigest() == sha
    exe.write_bytes(data)
    exe.chmod(0o755)
    cmd = [str(exe), "--nosystem_rc", "--nohome_rc"]
    if system == "macOS":
        cmd.append("--host_jvm_args=-Djava.net.preferIPv4Stack=true")
    else:
        cmd.append("--output_user_root=C:/b-native-smoke")

    def bazel(*args, capture=False):
        print("+", *cmd, *args)
        result = subprocess.run(cmd + list(args), check=True, text=True, encoding="utf-8", errors="replace",
                                stdout=subprocess.PIPE if capture else None)
        if capture:
            return result.stdout.strip()

    graph = bazel("mod", "graph", capture=True)
    for name, (version, *_) in PINS.items():
        assert set(re.findall(r"\b" + name + r"@([^\s]+)", graph)) == {version}, graph
    print("\n".join(line for line in graph.splitlines() if any(name + "@" in line for name in PINS)))
    bazel("test", "--nocache_test_results", "--test_output=errors", "//:weighted_diamond_test")
    bazel("build", "--output_groups=+layer,+runfiles_groups", "//:bundle")
    execroot = Path(bazel("info", "execution_root", capture=True))
    bin_dir = Path(bazel("info", "bazel-bin", capture=True))
    lock = json.loads(Path("MODULE.bazel.lock").read_bytes())["registryFileHashes"]
    assert all(lock.get(key) == digest for key, digest in hashes.items())
    for name, contents in files.items():
        root = execroot.parents[1] / "external" / (name + "+")
        for path, content in contents.items():
            assert (root / path).read_bytes() == content, path
        print("Verified Pages lock hashes and", len(contents), "resolved files for", name)
    inspect_layers(bin_dir, execroot)


if __name__ == "__main__":
    main()
