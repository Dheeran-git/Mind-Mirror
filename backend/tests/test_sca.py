"""Dependency scanning: version handling, the bundled advisory snapshot, and
the OSV.dev client (exercised against an in-process stand-in, never the
network)."""
from __future__ import annotations

import json

import httpx
import pytest

from backend import config
from backend.engines import sca
from backend.engines.advisory_db import ADVISORIES
from backend.engines.github_visualize import extract_sbom

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture(autouse=True)
def clean_state(monkeypatch):
    sca.clear_cache()
    monkeypatch.setattr(sca, "_TRANSPORT", None)
    monkeypatch.setattr(config, "SCA_ONLINE", True)
    yield
    sca.clear_cache()


# ----------------------------------------------------------------- versions

def test_version_ordering():
    vk = sca.version_key
    assert vk("4.17.15") < vk("4.17.19") < vk("4.17.21") < vk("4.18")
    assert vk("2.0-beta9") < vk("2.0") < vk("2.0.1")
    assert vk("1.0rc1") < vk("1.0") and vk("1.0.dev3") < vk("1.0")
    assert vk("5.3.18.RELEASE") == vk("5.3.18") == vk("v5.3.18")
    assert vk("32.0.0-jre") == vk("32.0.0") and vk("2.0.0") == vk("2")
    assert vk("1.0.post1") == vk("1.0")            # a post-release is not a pre-release
    assert vk("0.0.0-20220314234659-1baeb1ce4c0b") < vk("0.1.0")
    assert vk("10.0.0") > vk("9.9.9")              # numeric, not lexicographic


@pytest.mark.parametrize("entry,expected", [
    ({"ecosystem": "npm", "version": "^4.17.15"}, ("4.17.15", False)),
    ({"ecosystem": "npm", "version": "~1.2.3"}, ("1.2.3", False)),
    ({"ecosystem": "npm", "version": "4.17.15"}, ("4.17.15", True)),
    ({"ecosystem": "npm", "version": ">=1.0.0 <2.0.0"}, ("1.0.0", False)),
    ({"ecosystem": "npm", "version": "1.2.x"}, ("1.2", False)),
    ({"ecosystem": "npm", "version": "*"}, (None, False)),
    ({"ecosystem": "npm", "version": "latest"}, (None, False)),
    ({"ecosystem": "npm", "version": "workspace:*"}, (None, False)),
    ({"ecosystem": "npm", "version": "git+https://github.com/a/b.git#v1.2.3"}, (None, False)),
    ({"ecosystem": "npm", "version": "<2.0.0"}, (None, False)),
    ({"ecosystem": "pypi", "version": "2.19.1", "op": "=="}, ("2.19.1", True)),
    ({"ecosystem": "pypi", "version": "2.19", "op": ">="}, ("2.19", False)),
    ({"ecosystem": "pypi", "version": "2.19", "op": "~="}, ("2.19", False)),
    ({"ecosystem": "pypi", "version": "3.0", "op": "<"}, (None, False)),
    ({"ecosystem": "pypi", "version": "*", "op": ""}, (None, False)),
    ({"ecosystem": "pypi", "version": "==2.19.1"}, ("2.19.1", True)),      # Pipfile style
    ({"ecosystem": "go", "version": "v1.9.1"}, ("1.9.1", True)),
    ({"ecosystem": "maven", "version": "2.14.1"}, ("2.14.1", True)),
    ({"ecosystem": "maven", "version": "${log4j.version}"}, (None, False)),
    ({"ecosystem": "rubygems", "version": "~> 6.0.3"}, ("6.0.3", False)),
    ({"ecosystem": "crates", "version": "1.5"}, ("1.5", True)),
])
def test_declared_version(entry, expected):
    assert sca.declared_version(entry) == expected


# ----------------------------------------------------------- the snapshot

def test_snapshot_is_well_formed():
    seen = set()
    for eco, pkg, cve, sev, summary, ranges in ADVISORIES:
        assert eco in sca.OSV_ECOSYSTEM
        assert cve.startswith("CVE-") and cve.count("-") == 2
        assert sev in {"critical", "high", "medium", "low"}
        assert summary and not summary.endswith(".")
        assert (eco, pkg, cve) not in seen, f"duplicate {eco}/{pkg}/{cve}"
        seen.add((eco, pkg, cve))
        assert ranges
        for lo, hi in ranges:
            assert hi is None or lo == "0" or sca.version_key(lo) < sca.version_key(hi), (pkg, cve)


def _ids(eco, name, version):
    return [a["id"] for a in sca.match_offline(eco, name, version)]


def test_offline_matching_respects_ranges():
    assert _ids("npm", "lodash", "4.17.15") == ["CVE-2020-8203", "CVE-2021-23337", "CVE-2020-28500"]
    assert _ids("npm", "lodash", "4.17.19") == ["CVE-2021-23337", "CVE-2020-28500"]     # 8203 fixed in .19
    assert _ids("npm", "lodash", "4.17.21") == []
    assert _ids("npm", "lodash", "4.17.11") == ["CVE-2019-10744", "CVE-2020-8203", "CVE-2021-23337", "CVE-2020-28500"]
    # Log4Shell: vulnerable below 2.15.0, with the 2.12.2 and 2.3.1 backports clean of it
    log4j = "org.apache.logging.log4j:log4j-core"
    assert "CVE-2021-44228" in _ids("maven", log4j, "2.14.1")
    assert "CVE-2021-44228" not in _ids("maven", log4j, "2.12.2")
    assert "CVE-2021-44228" not in _ids("maven", log4j, "2.15.0")
    assert _ids("maven", log4j, "2.17.1") == []
    # a range that starts above zero
    assert "CVE-2024-39338" in _ids("npm", "axios", "1.6.0")
    assert "CVE-2024-39338" not in _ids("npm", "axios", "1.3.1")
    # names are compared the way each ecosystem compares them
    assert _ids("pypi", "PyYAML", "5.3") == _ids("pypi", "pyyaml", "5.3") != []
    assert _ids("pypi", "Flask_Cors", "3.0.8") == ["CVE-2020-25032"]
    # no fixed release: every version is affected and fixed_in is None
    hit = sca.match_offline("npm", "request", "2.88.2")[0]
    assert hit["fixed_in"] is None and hit["url"].endswith("CVE-2023-28155")
    # an unknown package is not in the snapshot (which is not the same as safe)
    assert _ids("npm", "left-pad", "1.0.0") == []


def test_fixed_in_names_the_fix_for_the_matching_range():
    hit = next(a for a in sca.match_offline("npm", "ws", "7.4.0") if a["id"] == "CVE-2024-37890")
    assert hit["fixed_in"] == "7.5.10"
    hit = next(a for a in sca.match_offline("npm", "ws", "8.2.0") if a["id"] == "CVE-2024-37890")
    assert hit["fixed_in"] == "8.17.1"


def test_find_in_text():
    code = "import lodash  # lodash==4.17.15\nconst deps = {\"axios\": \"^0.21.0\", \"left-pad\": \"1.0.0\"}\n"
    found = {d["package"]: d for d in sca.find_in_text(code)}
    assert set(found) == {"lodash", "axios"}
    assert found["lodash"]["line"] == 1 and found["axios"]["line"] == 2
    assert found["lodash"]["advisories"][0]["severity"] == "high"       # worst first
    assert sca.find_in_text("if version == 2.0:\n    pass\nlodash==4.17.21\n") == []


def test_scan_offline_reports_what_it_checked():
    sbom = [
        {"name": "lodash", "version": "^4.17.15", "ecosystem": "npm", "source": "package.json"},
        {"name": "react", "version": "^18.2.0", "ecosystem": "npm", "source": "package.json"},
        {"name": "requests", "version": "2.19.1", "op": "==", "ecosystem": "pypi", "source": "requirements.txt"},
        {"name": "fastapi", "version": "*", "op": "", "ecosystem": "pypi", "source": "requirements.txt"},
    ]
    out = sca.scan_offline(sbom)
    assert out["source"] == "bundled" and out["online"] is False
    assert (out["packages_total"], out["packages_checked"], out["packages_unversioned"]) == (4, 3, 1)
    assert out["vulnerable_packages"] == 2
    rows = out["vulnerabilities"]
    assert [r["severity"] for r in rows] == sorted(
        (r["severity"] for r in rows), key=["critical", "high", "medium", "low"].index)
    lodash = next(r for r in rows if r["package"] == "lodash")
    assert (lodash["version"], lodash["declared"], lodash["pinned"]) == ("4.17.15", "^4.17.15", False)
    req = next(r for r in rows if r["package"] == "requests")
    assert req["pinned"] is True and req["source"] == "requirements.txt"
    assert sum(out["by_severity"].values()) == len(rows)
    assert out["snapshot"]["advisories"] == len(ADVISORIES)


def test_sbom_parsers_feed_the_scanner():
    sbom = extract_sbom({
        "requirements.txt": "requests==2.19.1\nurllib3>=1.24  # comment\nflask\n-r other.txt\n",
        "web/package.json": json.dumps({"dependencies": {"lodash": "4.17.15"}, "devDependencies": {"vite": "^5.0.0"}}),
        "go.mod": "module x\n\nrequire (\n\tgithub.com/gin-gonic/gin v1.7.0\n)\n",
        "pom.xml": "<dependency><groupId>org.apache.logging.log4j</groupId>"
                   "<artifactId>log4j-core</artifactId><version>2.14.1</version></dependency>",
    })
    out = sca.scan_offline(sbom)
    flagged = {r["package"] for r in out["vulnerabilities"]}
    assert {"requests", "urllib3", "lodash", "vite", "github.com/gin-gonic/gin",
            "org.apache.logging.log4j:log4j-core"} <= flagged
    assert out["packages_unversioned"] == 1                  # bare "flask"
    pins = {r["package"]: r["pinned"] for r in out["vulnerabilities"]}
    assert pins["requests"] is True and pins["urllib3"] is False


# ------------------------------------------------------------------ CVSS

@pytest.mark.parametrize("vector,score", [
    ("CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:H/A:H", 9.8),
    ("CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:C/C:H/I:H/A:H", 10.0),
    ("CVSS:3.1/AV:N/AC:L/PR:N/UI:R/S:C/C:L/I:L/A:N", 6.1),
    ("CVSS:3.0/AV:N/AC:L/PR:N/UI:N/S:U/C:N/I:N/A:H", 7.5),
    ("CVSS:3.1/AV:L/AC:H/PR:H/UI:R/S:U/C:L/I:N/A:N", 1.8),
    ("CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:N/I:N/A:N", 0.0),
])
def test_cvss3_base_score(vector, score):
    assert sca.cvss3_base_score(vector) == score


def test_cvss_rejects_what_it_cannot_score():
    assert sca.cvss3_base_score("CVSS:4.0/AV:N/AC:L/AT:N/PR:N/UI:N/VC:H/VI:H/VA:H/SC:N/SI:N/SA:N") is None
    assert sca.cvss3_base_score("not a vector") is None


# ------------------------------------------------- OSV.dev (stand-in server)

GHSA = {
    "id": "GHSA-35jh-r3h4-6jhm", "aliases": ["CVE-2021-23337"],
    "summary": "Command Injection in lodash",
    "database_specific": {"severity": "HIGH"},
    "affected": [{"package": {"ecosystem": "npm", "name": "lodash"},
                  "ranges": [{"type": "SEMVER", "events": [{"introduced": "0"}, {"fixed": "4.17.21"}]}]}],
}
PYSEC = {
    "id": "PYSEC-2018-28", "aliases": ["CVE-2018-18074", "GHSA-x84v-xcm2-53pg"],
    "details": "The Requests package before 2.20.0 sends an HTTP Authorization header to an http URI. More text.",
    "severity": [{"type": "CVSS_V3", "score": "CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:H/A:H"}],
    "affected": [{"package": {"ecosystem": "PyPI", "name": "requests"},
                  "ranges": [{"type": "ECOSYSTEM", "events": [{"introduced": "0"}, {"fixed": "2.20.0"}]}]}],
}
GHSA_SAME = {
    "id": "GHSA-x84v-xcm2-53pg", "aliases": ["CVE-2018-18074"],
    "summary": "Insufficiently Protected Credentials in Requests",
    "database_specific": {"severity": "MODERATE"},
    "affected": [{"package": {"ecosystem": "PyPI", "name": "requests"},
                  "ranges": [{"type": "ECOSYSTEM", "events": [{"introduced": "0"}, {"fixed": "2.20.0"}]}]}],
}
UNRATED = {"id": "GO-2024-0001", "summary": "Something in gin", "affected": []}
RECORDS = {r["id"]: r for r in (GHSA, PYSEC, GHSA_SAME, UNRATED)}
BY_PACKAGE = {
    ("npm", "lodash"): ["GHSA-35jh-r3h4-6jhm"],
    ("PyPI", "requests"): ["PYSEC-2018-28", "GHSA-x84v-xcm2-53pg"],
    ("Go", "github.com/gin-gonic/gin"): ["GO-2024-0001"],
}
SBOM = [
    {"name": "lodash", "version": "^4.17.15", "ecosystem": "npm", "source": "package.json"},
    {"name": "Requests", "version": "2.19.1", "op": "==", "ecosystem": "pypi", "source": "requirements.txt"},
    {"name": "github.com/gin-gonic/gin", "version": "v1.7.0", "ecosystem": "go", "source": "go.mod"},
    {"name": "react", "version": "18.2.0", "ecosystem": "npm", "source": "package.json"},
]


def _osv(log: list, *, fail: str | None = None):
    def handler(request: httpx.Request) -> httpx.Response:
        log.append((request.method, request.url.path))
        if fail == "500":
            return httpx.Response(500, text="boom")
        if fail == "connect":
            raise httpx.ConnectError("no route", request=request)
        if fail == "shape":
            return httpx.Response(200, json={"results": []})
        if request.url.path == "/v1/querybatch":
            queries = json.loads(request.content)["queries"]
            log.append(("queries", queries))
            return httpx.Response(200, json={"results": [
                {"vulns": [{"id": i, "modified": "x"} for i in BY_PACKAGE.get(
                    (q["package"]["ecosystem"], q["package"]["name"]), [])]}
                for q in queries
            ]})
        vid = request.url.path.rsplit("/", 1)[-1]
        return httpx.Response(200, json=RECORDS[vid]) if vid in RECORDS else httpx.Response(404)
    return httpx.MockTransport(handler)


async def test_osv_results_are_normalised(monkeypatch):
    log: list = []
    monkeypatch.setattr(sca, "_TRANSPORT", _osv(log))
    out = await sca.scan(SBOM)
    assert out["source"] == "osv.dev" and out["online"] is True and out["error"] is None
    assert (out["packages_checked"], out["vulnerable_packages"]) == (4, 3)

    queries = next(x[1] for x in log if x[0] == "queries")
    assert queries == [
        {"package": {"name": "lodash", "ecosystem": "npm"}, "version": "4.17.15"},
        {"package": {"name": "requests", "ecosystem": "PyPI"}, "version": "2.19.1"},      # normalised name
        {"package": {"name": "github.com/gin-gonic/gin", "ecosystem": "Go"}, "version": "1.7.0"},  # no "v"
        {"package": {"name": "react", "ecosystem": "npm"}, "version": "18.2.0"},
    ]

    rows = {r["package"]: r for r in out["vulnerabilities"]}
    assert len(out["vulnerabilities"]) == 3              # the two requests records are one vulnerability
    lodash = rows["lodash"]
    assert (lodash["id"], lodash["severity"], lodash["fixed_in"]) == ("CVE-2021-23337", "high", "4.17.21")
    assert lodash["url"] == "https://osv.dev/vulnerability/GHSA-35jh-r3h4-6jhm"
    assert "GHSA-35jh-r3h4-6jhm" in lodash["aliases"]
    req = rows["Requests"]
    assert req["id"] == "CVE-2018-18074"
    assert req["severity"] == "medium"                   # the rated GHSA record wins over the PYSEC one
    assert req["summary"] == "Insufficiently Protected Credentials in Requests"
    assert req["fixed_in"] == "2.20.0" and req["pinned"] is True
    gin = rows["github.com/gin-gonic/gin"]
    assert (gin["id"], gin["severity"], gin["fixed_in"]) == ("GO-2024-0001", "medium", None)


async def test_osv_answers_are_cached(monkeypatch):
    log: list = []
    monkeypatch.setattr(sca, "_TRANSPORT", _osv(log))
    first = await sca.scan(SBOM)
    calls = len(log)
    second = await sca.scan(SBOM)
    assert len(log) == calls                             # nothing asked twice
    assert [r["id"] for r in second["vulnerabilities"]] == [r["id"] for r in first["vulnerabilities"]]


@pytest.mark.parametrize("fail,phrase", [
    ("500", "HTTP 500"),
    ("connect", "could not be reached"),
    ("shape", "lookup failed"),
])
async def test_falls_back_to_the_snapshot(monkeypatch, fail, phrase):
    monkeypatch.setattr(sca, "_TRANSPORT", _osv([], fail=fail))
    out = await sca.scan(SBOM)
    assert out["source"] == "bundled" and out["online"] is False
    assert phrase in out["error"]
    assert {"lodash", "Requests", "github.com/gin-gonic/gin"} == {r["package"] for r in out["vulnerabilities"]}


async def test_offline_mode_never_touches_the_network(monkeypatch):
    log: list = []
    monkeypatch.setattr(sca, "_TRANSPORT", _osv(log))
    monkeypatch.setattr(config, "SCA_ONLINE", False)
    out = await sca.scan(SBOM)
    assert out["source"] == "bundled" and not log
    assert "turned off" in out["error"]


async def test_empty_sbom_makes_no_request(monkeypatch):
    log: list = []
    monkeypatch.setattr(sca, "_TRANSPORT", _osv(log))
    out = await sca.scan([{"name": "flask", "version": "*", "ecosystem": "pypi", "source": "r.txt"}])
    assert not log and out["vulnerabilities"] == [] and out["packages_unversioned"] == 1
