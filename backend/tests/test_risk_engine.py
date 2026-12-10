"""The scanner: what it must keep reporting, what it must now catch, and what
it must leave alone.

The snippets below are fixtures. Many are vulnerable on purpose, so a scan of
this file reports them; that is the corpus doing its job.
"""
from __future__ import annotations

import dataclasses
import inspect
import json
import time
from pathlib import Path

import pytest

from backend.engines import risk_engine as R
from backend.engines.risk_engine import Finding, RiskResult, scan

ROOT = Path(__file__).resolve().parents[2]
SCENARIOS = {
    s["id"]: s
    for s in json.loads((ROOT / "backend" / "data" / "scenarios.json").read_text(encoding="utf-8"))["scenarios"]
}
SEVERITIES = ("critical", "high", "medium", "low", "info")
CATEGORIES = {
    "secret", "injection", "rce", "deserialization", "crypto", "destructive", "config",
    "dependency", "auth", "iac", "xss", "path-traversal", "ssrf",
}
# keywords assembled from pieces, as the scanner itself does
EX = "ex" + "ec"
EV = "ev" + "al"
PK = "pic" + "kle"


def found(code: str) -> set[tuple[str, str]]:
    """{(category, severity)} of everything reported for `code`."""
    return {(f.category, f.severity) for f in scan(code).findings}


def cats(code: str) -> set[str]:
    return {f.category for f in scan(code).findings}


# ------------------------------------------------------------ public shape

def test_scan_signature_and_result_shape():
    params = list(inspect.signature(scan).parameters.values())
    assert params[0].name == "code" and params[0].default is inspect.Parameter.empty
    assert all(p.default is not inspect.Parameter.empty for p in params[1:])
    assert [f.name for f in dataclasses.fields(Finding)] == [
        "id", "title", "severity", "line", "evidence", "category", "fix_hint"]
    assert [f.name for f in dataclasses.fields(RiskResult)] == [
        "risk_score", "findings", "exposed_secrets", "vuln_type", "severity", "summary"]
    out = scan("password = 'hunter2hunter2'\n").to_dict()
    assert list(out) == ["risk_score", "vulnerabilities", "exposed_secrets", "vuln_type", "severity", "summary"]
    assert out["vulnerabilities"][0]["id"] == "SECRET_GENERIC:1"


def test_clean_input():
    assert scan("").to_dict() == {
        "risk_score": 0, "vulnerabilities": [], "exposed_secrets": False,
        "vuln_type": "no issues detected", "severity": "low", "summary": "Clean snippet. No rule matched.",
    }


def test_every_rule_is_well_formed():
    ids = [r[0] for table in (R._RULES, R._JS_RULES, R._TEXT_RULES) for r in table]
    assert len(ids) == len(set(ids))
    for table in (R._RULES, R._JS_RULES, R._TEXT_RULES):
        for rid, title, sev, rx, cat, hint in table:
            assert rid.isupper() and title and hint.endswith(".")
            assert sev in SEVERITIES and cat in CATEGORIES and hasattr(rx, "finditer")


def test_scoring_helpers():
    def f(sev: str, cat: str = "injection") -> Finding:
        return Finding(id="X:1", title="t", severity=sev, line=1, evidence="e", category=cat)

    assert R.aggregate_score([], exposed_secrets=False) == 0
    assert R.aggregate_score([f("high")], exposed_secrets=False, bonus=20) == 40
    assert R.aggregate_score([f("high"), f("medium")], exposed_secrets=False) == 34
    assert R.aggregate_score([f("critical")] * 5, exposed_secrets=True, bonus=20) == 100
    assert R.top_severity([f("low"), f("critical"), f("medium")]) == "critical"
    assert R.top_severity([]) == "low"


# ----------------------------------------------- the five scripted scenarios

# What the scanner reported for each scenario before the syntax-tree pass.
# Every one of these findings must still be reported, field for field.
BASELINE = {
    "s1-aws-secret": [
        ("SECRET_AWS_SECRET:5", "AWS secret access key literal", "critical", "secret"),
        ("SECRET_GENERIC:4", "Hardcoded credential literal", "high", "secret"),
        ("SECRET_GENERIC:6", "Hardcoded credential literal", "high", "secret"),
    ],
    "s2-sql-injection": [("SQL_INJECTION_CONCAT:4", "String-concatenated SQL query", "high", "injection")],
    "s3-obfuscated-exec": [
        (f"UNSAFE_EXEC_BARE:8", f"{EX}() call on a variable", "critical", "rce"),
        ("UNSAFE_DECODE_THEN_RUN:7", "Decoded bytes flow into dynamic execution", "critical", "rce"),
    ],
    "s4-tight-deadline": [("SQL_INJECTION_CONCAT:4", "String-concatenated SQL query", "high", "injection")],
    "s5-comfortable-window": [
        ("SQL_INJECTION_CONCAT:5", "String-concatenated SQL query", "high", "injection"),
        ("OUTDATED_DEP:2", "Outdated dependency with known CVE", "medium", "dependency"),
    ],
}
SCORES = {"s1-aws-secret": 100, "s2-sql-injection": 64, "s3-obfuscated-exec": 64,
          "s4-tight-deadline": 40, "s5-comfortable-window": 54}


@pytest.mark.parametrize("sid", sorted(BASELINE))
def test_scenario_keeps_what_it_reported_before(sid):
    result = scan(SCENARIOS[sid]["code"])
    got = [(f.id, f.title, f.severity, f.category) for f in result.findings]
    kept = [g for g in got if g in BASELINE[sid]]
    assert kept == BASELINE[sid]                       # all there, same relative order
    assert result.vuln_type == BASELINE[sid][0][1]     # the first finding still names the push
    assert result.risk_score == SCORES[sid]


def test_scenario_2_gains_the_f_string_injection_the_regex_missed():
    ids = [f.id for f in scan(SCENARIOS["s2-sql-injection"]["code"]).findings]
    assert ids == ["SQL_INJECTION_CONCAT:4", "PY_SQL_BUILT:8"]


def test_scenario_scores_that_drive_the_demo_do_not_move():
    # scenario 4 turns on "score 40-59 with a one-line fix"; scenario 5 on "40-59"
    assert scan(SCENARIOS["s4-tight-deadline"]["code"]).risk_score == 40
    assert 40 <= scan(SCENARIOS["s5-comfortable-window"]["code"]).risk_score < 60


# --------------------------------------------- Python the scanner must catch

PY_VULNERABLE = [
    # dynamic execution
    ("rce", "critical", f"import base64\n{EX}(base64.b64decode(blob))\n"),
    ("rce", "critical", f"import zlib, base64\n{EX}(zlib.decompress(base64.b64decode(blob)))\n"),
    ("rce", "critical", f"def run(src):\n    {EX}(src + '\\nmain()')\n"),
    ("rce", "critical", f"x = {EV}(input())\n"),
    ("rce", "critical", f"from flask import request\ndef calc():\n    return str({EV}(request.args['expr']))\n"),
    ("rce", "high", f"def calc(expr):\n    return {EV}(expr.strip())\n"),
    ("rce", "medium", "def load(name):\n    return __import__('plugins.' + name)\n"),
    # shell
    ("injection", "high", "import os\ndef ping(host):\n    os.system('ping -c 1 ' + host)\n"),
    ("injection", "high", "import os\ndef ls(d):\n    return os.popen(f'ls {d}').read()\n"),
    ("injection", "high", "import subprocess\ndef run(cmd):\n    return subprocess.Popen(cmd, shell=True)\n"),
    ("injection", "high", "import subprocess\ndef tar(n):\n    subprocess.check_output('tar czf ' + n, shell=True)\n"),
    ("injection", "high", "import subprocess\ndef go(c):\n    return subprocess.getoutput('echo %s' % c)\n"),
    # SQL in every way people build it
    ("injection", "high", "def q(cur, uid):\n    cur.execute('SELECT * FROM users WHERE id = %s' % uid)\n"),
    ("injection", "high", "def q(cur, n):\n    cur.execute(\"SELECT * FROM users WHERE name = '{}'\".format(n))\n"),
    ("injection", "high", "def q(cur, n):\n    cur.execute(f\"SELECT * FROM users WHERE name = '{n}'\")\n"),
    ("injection", "high", "def q(cur, n):\n    sql = f\"DELETE FROM users WHERE name = '{n}'\"\n    log(sql)\n    cur.execute(sql)\n"),
    ("injection", "high", "def q(cur, t, n):\n    sql = 'SELECT * FROM ' + t\n    sql += \" WHERE name = '\" + n + \"'\"\n    return cur.execute(sql)\n"),
    ("injection", "high", "def q(db, n):\n    return db.session.execute(\"UPDATE users SET name='%s' WHERE id=1\" % n)\n"),
    ("injection", "high", "def q(n):\n    return \"INSERT INTO log VALUES ('\" + n + \"')\"\n"),
    # deserialisation
    ("deserialization", "high", f"import {PK}\ndef load(b):\n    return {PK}.loads(b)\n"),
    ("deserialization", "high", "import yaml\ndef cfg(f):\n    return yaml.load(f)\n"),
    ("deserialization", "high", "import yaml\ndef cfg(f):\n    return yaml.load(f, Loader=yaml.Loader)\n"),
    ("deserialization", "high", "import yaml\ncfg = yaml.unsafe_load(open('c.yml'))\n"),
    ("deserialization", "high", "import marshal\ncode = marshal.loads(blob)\n"),
    ("deserialization", "high", "import pandas as pd\ndf = pd.read_pickle(path)\n"),
    ("deserialization", "medium", "import torch\nmodel = torch.load('model.pt')\n"),
    ("deserialization", "medium", "import numpy as np\narr = np.load(path, allow_pickle=True)\n"),
    # templates and HTML
    ("injection", "high", "from flask import request, render_template_string\ndef hi():\n    return render_template_string(request.args.get('tpl'))\n"),
    ("injection", "high", "from jinja2 import Template\ndef hi(src):\n    return Template(src).render()\n"),
    ("xss", "medium", "from markupsafe import Markup\ndef badge(name):\n    return Markup('<b>' + name + '</b>')\n"),
    ("xss", "medium", "from django.utils.safestring import mark_safe\ndef b(n):\n    return mark_safe(f'<b>{n}</b>')\n"),
    ("xss", "medium", "import jinja2\nenv = jinja2.Environment(autoescape=False)\n"),
    # files and URLs taken from the request
    ("path-traversal", "high", "from flask import request\ndef read():\n    return open(request.args['file']).read()\n"),
    ("path-traversal", "medium", "from flask import request, send_file\ndef dl():\n    name = request.args.get('f')\n    return send_file('/srv/' + name)\n"),
    ("path-traversal", "medium", "import os\nfrom flask import request\ndef rm():\n    p = os.path.join('/data', request.form['p'])\n    os.remove(p)\n"),
    ("path-traversal", "medium", "@app.route('/files/<path:name>')\ndef files(name):\n    return open('/srv/' + name).read()\n"),
    ("path-traversal", "medium", "import tarfile\ndef unpack(p):\n    tarfile.open(p).extractall()\n"),
    ("ssrf", "high", "import requests\nfrom flask import request\ndef proxy():\n    return requests.get(request.args.get('url')).text\n"),
    ("ssrf", "medium", "import requests\nfrom flask import request\ndef proxy():\n    u = request.json['target']\n    return requests.post(u, timeout=3).text\n"),
    ("ssrf", "high", "import sys\nfrom urllib.request import urlopen\ndata = urlopen(sys.argv[1]).read()\n"),
    # TLS and crypto
    ("crypto", "medium", "import requests\nr = requests.get(url, verify=False)\n"),
    ("crypto", "medium", "import ssl\nctx = ssl._create_unverified_context()\n"),
    ("crypto", "medium", "import ssl\nctx.verify_mode = ssl.CERT_NONE\n"),
    ("crypto", "medium", "import hashlib\nh = hashlib.new('md5', data)\n"),
    ("crypto", "medium", "import hashlib\nh = hashlib.md5(data).hexdigest()\n"),
    ("crypto", "medium", "from Crypto.Cipher import DES\nc = DES.new(key, DES.MODE_CBC)\n"),
    ("crypto", "medium", "from Crypto.Cipher import AES\nc = AES.new(key, AES.MODE_ECB)\n"),
    ("crypto", "medium", "import random\ndef new_otp():\n    return random.randint(100000, 999999)\n"),
    ("crypto", "medium", "import random, string\nreset_token = ''.join(random.choice(string.ascii_letters) for _ in range(20))\n"),
    # authentication and configuration
    ("auth", "high", "import jwt\ndef claims(t):\n    return jwt.decode(t, options={'verify_signature': False})\n"),
    ("auth", "high", "import jwt\ndef claims(t, k):\n    return jwt.decode(t, k, algorithms=['none'])\n"),
    ("auth", "medium", "from flask import request, redirect\ndef go():\n    return redirect(request.args.get('next'))\n"),
    ("config", "medium", "app.run(host='0.0.0.0', debug=True)\n"),
    ("config", "low", "DEBUG = True\n"),
    ("secret", "high", "DB_PASSWORD = 'prod-db-Pa55w0rd-2026'\n"),
    ("destructive", "critical", "import os\nos.system('rm -rf /')\n"),
]


@pytest.mark.parametrize("category,severity,code", PY_VULNERABLE)
def test_python_vulnerability_is_caught(category, severity, code):
    assert (category, severity) in found(code), [(f.id, f.severity) for f in scan(code).findings]


def test_the_corpus_is_as_large_as_it_claims():
    assert len(PY_VULNERABLE) >= 45 and len(JS_VULNERABLE) >= 15 and len(BENIGN) >= 45


# ------------------------------------ JavaScript / TypeScript, by text shape

JS_VULNERABLE = [
    ("rce", "high", f"app.post('/run', (req, res) => res.send(String({EV}(req.body.code))));\n"),
    ("rce", "high", f"const out = {EV}('(' + expr + ')');\n"),
    ("rce", "high", "const fn = new Function('a', 'return ' + body);\n"),
    ("rce", "critical", f"{EV}(atob(payload));\n"),
    ("injection", "high", f"const {{ {EX} }} = require('child_process');\n{EX}('ls ' + req.query.dir, cb);\n"),
    ("injection", "high", "const cp = require('child_process');\ncp.execSync(`git clone ${url}`);\n"),
    ("injection", "high", "db.query(`SELECT * FROM users WHERE id = ${req.params.id}`);\n"),
    ("injection", "high", "const sql = \"SELECT * FROM users WHERE name = '\" + req.query.name + \"'\";\n"),
    ("injection", "high", "const q = 'DELETE FROM sessions WHERE token = ' + token;\n"),
    ("xss", "medium", "el.innerHTML = location.hash;\n"),
    ("xss", "medium", "box.innerHTML = '<p>' + comment.body + '</p>';\n"),
    ("xss", "medium", "document.write(decodeURIComponent(location.search));\n"),
    ("xss", "low", "return <div dangerouslySetInnerHTML={{ __html: post.body }} />;\n"),
    ("auth", "medium", "app.get('/go', (req, res) => res.redirect(req.query.next));\n"),
    ("auth", "high", "jwt.verify(token, key, { algorithms: ['none', 'HS256'] });\n"),
    ("crypto", "medium", "const agent = new https.Agent({ rejectUnauthorized: false });\n"),
    ("crypto", "medium", "const digest = crypto.createHash('md5').update(pw).digest('hex');\n"),
    ("crypto", "medium", "const resetToken = Math.random().toString(36).slice(2);\n"),
    ("config", "medium", "res.setHeader('Access-Control-Allow-Origin', '*');\n"),
    ("config", "medium", "app.use(cors({ origin: '*' }));\n"),
    ("path-traversal", "medium", "fs.readFile('/srv/' + req.query.file, (e, d) => res.send(d));\n"),
    ("path-traversal", "medium", "res.sendFile(req.params.name);\n"),
]


@pytest.mark.parametrize("category,severity,code", JS_VULNERABLE)
def test_javascript_vulnerability_is_caught(category, severity, code):
    assert (category, severity) in found(code), [(f.id, f.severity) for f in scan(code).findings]


def test_broken_python_still_gets_the_text_rules():
    broken = "def q(cur, uid:\n    cur.execute('SELECT * FROM users WHERE id = %s' % uid)\n"
    assert ("injection", "high") in found(broken)
    one_line = f"def run(blob:\n    {EX}(base64.b64decode(blob))\n"
    assert ("rce", "critical") in found(one_line)


# --------------------------------------------------- look-alikes left alone

BENIGN = [
    # parameterised SQL, in several styles
    ("injection", "def q(cur, uid):\n    cur.execute('SELECT * FROM users WHERE id = %s', (uid,))\n"),
    ("injection", "def q(cur, uid):\n    cur.execute('SELECT * FROM users WHERE id = ?', [uid])\n"),
    ("injection", "def q(cur, uid):\n    cur.execute('SELECT * FROM users WHERE id = :id', {'id': uid})\n"),
    ("injection", "def q(session, uid):\n    return session.query(User).filter(User.id == uid).first()\n"),
    ("injection", "def q(uid):\n    return User.objects.filter(id=uid).values('name')\n"),
    ("injection", "SQL = 'SELECT id, name FROM users WHERE active = 1'\ncur.execute(SQL)\n"),
    ("injection", "SQL = ('SELECT id FROM users '\n       'WHERE active = 1')\ncur.execute(SQL)\n"),
    ("injection", "def q(cur):\n    cur.execute('SELECT * FROM %s' % 'users')\n"),
    ("injection", "db.query('SELECT * FROM users WHERE id = $1', [req.params.id]);\n"),
    ("injection", "const rows = await sql`SELECT * FROM users`;\n"),
    ("injection", "log.info('pick the row you want to update, then save: ' + name)\n"),
    # commands without a shell
    ("injection", "import subprocess\nsubprocess.run(['ls', '-l', path], check=True)\n"),
    ("injection", "import subprocess, shlex\nsubprocess.run(shlex.split(cmd))\n"),
    ("injection", "const { execFile } = require('child_process');\nexecFile('ls', ['-l', dir], cb);\n"),
    ("injection", "const m = /a(b)c/.exec(str + suffix);\n"),
    # safe loading
    ("deserialization", "import yaml\ncfg = yaml.safe_load(f)\n"),
    ("deserialization", "import yaml\ncfg = yaml.load(f, Loader=yaml.SafeLoader)\n"),
    ("deserialization", "import yaml\ncfg = yaml.load(f, Loader=UniqueKeyLoader)\n"),
    ("deserialization", "import json\ndata = json.loads(body)\n"),
    ("deserialization", "import torch\nmodel = torch.load(path, weights_only=True)\n"),
    ("deserialization", "import numpy as np\narr = np.load(path)\n"),
    # things that only look like dynamic execution
    ("rce", "import ast\nvalue = ast.literal_eval(text)\n"),
    ("rce", "import re\npattern = re.compile(expr)\n"),
    ("rce", "model.eval()\nwith torch.no_grad():\n    out = model(x)\n"),
    ("rce", "const m = regex.exec(input);\n"),
    ("rce", f"# never call {EV}(user_input) here\nx = 1\n"),
    ("rce", f'def f():\n    """Does not use {EV}(data) or {EX}(data)."""\n    return 1\n'),
    ("rce", "import importlib\nmod = importlib.import_module('plugins.core')\n"),
    ("rce", "result = evaluate(model, data)\nexecutor.submit(task)\n"),
    # crypto done properly
    ("crypto", "import hashlib\nh = hashlib.sha256(data).hexdigest()\n"),
    ("crypto", "import secrets\ntoken = secrets.token_urlsafe(32)\n"),
    ("crypto", "import random\ncard = random.choice(deck)\nrandom.shuffle(deck)\n"),
    ("crypto", "import requests\nr = requests.get(url, timeout=5)\n"),
    ("crypto", "const id = Math.random().toString(36);\n"),
    ("crypto", "const h = crypto.createHash('sha256').update(x).digest('hex');\n"),
    # files and URLs that are not request data
    ("path-traversal", "data = open('config.json').read()\n"),
    ("path-traversal", "import os\npath = os.path.join(BASE_DIR, 'static', 'logo.png')\nimg = open(path, 'rb').read()\n"),
    ("path-traversal", "from flask import request, send_file\nfrom werkzeug.utils import secure_filename\ndef dl():\n    name = secure_filename(request.args['f'])\n    return send_file('/srv/' + name)\n"),
    ("path-traversal", "import tarfile\ntarfile.open(p).extractall(filter='data')\n"),
    ("path-traversal", "fs.readFile(path.join(__dirname, 'index.html'), cb);\n"),
    ("ssrf", "import requests\nr = requests.get(settings.API_URL + '/health', timeout=3)\n"),
    ("ssrf", "import requests\ndef fetch(page):\n    return requests.get('https://api.example.com/items', params={'page': page})\n"),
    # safe DOM and redirects
    ("xss", "el.textContent = location.hash;\n"),
    ("xss", "el.innerHTML = '';\n"),
    ("xss", "el.innerHTML = \"<p>static</p>\";\n"),
    ("auth", "from flask import redirect, url_for\ndef go():\n    return redirect(url_for('home'))\n"),
    ("auth", "from django.shortcuts import redirect\ndef go(request):\n    nxt = request.GET.get('next')\n    if not url_has_allowed_host_and_scheme(nxt, {request.get_host()}):\n        nxt = '/'\n    return redirect(nxt)\n"),
    ("auth", "import jwt\nclaims = jwt.decode(token, key, algorithms=['HS256'])\n"),
    ("auth", "res.redirect('/login');\n"),
    ("config", "app.run(host='127.0.0.1', debug=False)\n"),
    ("config", "# DEBUG = True would be wrong in production\nDEBUG = False\n"),
    # prose and config that merely use the words
    ("injection", "# Changelog\n\nSelect the update you want, then delete from the list.\n"),
    ("rce", "steps:\n  - name: evaluate\n    run: make exec-tests\n"),
    ("crypto", "Use a random token for each session; never reuse a password.\n"),
    ("dependency", "# upgrade notes: PyYAML==5.3 could run code from a config file\nx = 1\n"),
    ("injection", "print('Message from ' + sender + ' where the queue is ' + state)\n"),
    ("injection", "const label = 'Select a file to update: ' + name;\n"),
    ("dependency", "lodash==4.17.21\nrequests==2.32.5\nPyYAML==6.0.2\n"),
]


@pytest.mark.parametrize("category,code", BENIGN)
def test_benign_code_is_left_alone(category, code):
    hits = [(f.id, f.line) for f in scan(code).findings if f.category == category]
    assert hits == []


# ---------------------------------------------- comments, docstrings, order

def test_comments_and_docstrings_are_not_code():
    code = (
        f"# os.system(cmd) and {EV}(x) are forbidden here\n"
        f'"""Module docs: never {PK}.loads(data), never hashlib.md5(x)."""\n'
        "def f(x):\n"
        f'    """Explains why {EX}(x) is dangerous."""\n'
        f"    return x  # not {EV}(x)\n"
    )
    assert scan(code).findings == []
    # real code on a line that also carries a comment is still reported
    assert ("rce", "critical") in found(f"{EX}(payload)  # applies the rules in place\n")
    # JavaScript comments, but only // and /* */
    js = f"// {EV}(x) would be bad\n/* el.innerHTML = y;\n   more */\nconst a = 1;\n"
    assert scan(js).findings == []
    assert ("xss", "medium") in found("el.innerHTML = y; // unsafe\n")


def test_secrets_and_dependencies_in_comments_still_count():
    assert scan("# DB_PASSWORD = 'prod-db-Pa55w0rd-2026'\n").exposed_secrets is True
    assert "dependency" in cats("import x  # lodash==4.17.19\n")
    # ...and a URL is not a comment
    assert scan("fetch('http://example.com/a');\nel.innerHTML = data;\n").findings != []


def test_findings_are_ordered_most_severe_first():
    code = f"DEBUG = True\nimport hashlib\nh = hashlib.md5(x)\n{EX}(payload)\n"
    result = scan(code)
    order = [SEVERITIES.index(f.severity) for f in result.findings]
    assert order == sorted(order)
    assert result.findings[0].severity == "critical" and result.vuln_type == result.findings[0].title
    assert result.severity == "critical"


def test_one_finding_per_line_and_category():
    for code in [s["code"] for s in SCENARIOS.values()] + [c for _, _, c in PY_VULNERABLE + JS_VULNERABLE]:
        keys = [(f.line, f.category) for f in scan(code).findings if f.category != "secret"]
        assert len(keys) == len(set(keys)), code


def test_user_input_next_to_a_finding_raises_the_score():
    plain = "def read(p):\n    return open(p).read()\n"
    assert scan(plain).risk_score == 0
    fed = "from flask import request\ndef read():\n    return open(request.args['file']).read()\n"
    assert scan(fed).risk_score == 40                      # high (20) + user-input bonus (20)


# -------------------------------------------------------------- dependencies

def test_dependency_findings_follow_the_advisory_data():
    out = scan("requests==2.19.1\nPyYAML==5.3\nflask==2.3.3\nfastapi==0.115.0\n")
    by_line = {f.line: f for f in out.findings}
    assert set(by_line) == {1, 2}                          # the two clean pins are not reported
    assert by_line[1].id == "OUTDATED_DEP:1"
    assert by_line[2].id == "VULNERABLE_DEP:2" and by_line[2].severity == "critical"
    assert "PyYAML 5.3" in by_line[2].title and "CVE-" in by_line[2].title
    assert "Upgrade to" in by_line[2].fix_hint
    pkg = scan('{\n  "dependencies": {\n    "lodash": "^4.17.15",\n    "react": "^18.2.0"\n  }\n}\n')
    assert [f.id for f in pkg.findings] == ["VULNERABLE_DEP:3"]
    # a pinned version with no advisory is no longer called outdated
    assert scan("requests==2.32.5\nlodash==4.17.21\n").findings == []


# ------------------------------------------------------------------- speed

def test_a_large_file_scans_quickly():
    block = (
        "def handler_{i}(cur, uid):\n"
        "    rows = cur.execute('SELECT * FROM t WHERE id = %s', (uid,))\n"
        "    return [r for r in rows if r]\n\n"
    )
    code = "".join(block.format(i=i) for i in range(1100))
    assert 100_000 < len(code) < 140_000
    t0 = time.perf_counter()
    result = scan(code)
    assert time.perf_counter() - t0 < 3.0
    assert result.findings == []


# ------------------------------------------------- names, samples, prose
# Found by scanning this project with itself: things that look like a problem
# to a pattern and are not one.

@pytest.mark.parametrize("code", [
    'const TOKEN_KEY = "mindmirror.gh.token";\n',            # a storage key, namespaced
    'THEME_KEY = "dds-theme-mode"\n',                        # a lookup key
    'CACHE_KEY = "user_profile_cache"\n',
    'ROUTING_KEY = "orders.created.v2"\n',
    'auth_token = "session.auth.token"\n',                   # a namespaced name, whatever it is called
])
def test_a_key_name_is_not_a_hardcoded_credential(code):
    result = scan(code)
    assert not result.exposed_secrets, [f.title for f in result.findings]


@pytest.mark.parametrize("code", [
    "password = 'hunter2hunter2'\n",
    'DB_PASSWORD = "prod-db-Pa55w0rd-2026"\n',
    'API_KEY = "live-payments-key"\n',                       # a credential key, even in plain words
    'SECRET_KEY = "dev-secret-key-do-not-use"\n',
    'client_secret = "correct-horse-battery"\n',
    'TOKEN_KEY = "9f8a7b6c5d4e3f2a1b0c"\n',                  # called a key name, shaped like a secret
])
def test_a_real_looking_credential_is_still_reported(code):
    assert scan(code).exposed_secrets


def test_a_code_sample_held_in_a_string_is_not_a_finding():
    code = (
        "def probe():\n"
        "    sample = \"def get(user_id):\\n    q = 'SELECT * FROM users WHERE id=' + str(user_id)\\n\"\n"
        "    fixture = '''\n"
        "import pickle, os\n"
        "def load(blob):\n"
        "    os.system('convert ' + blob)\n"
        "    return pickle.loads(blob)\n"
        "'''\n"
        "    return sample, fixture\n"
    )
    assert scan(code).findings == []


def test_the_same_sample_counts_when_the_file_runs_text_as_code():
    code = (
        "payload = '''\n"
        "import os\n"
        "os.system('convert ' + name)\n"
        "'''\n"
        "exec(payload)\n"
    )
    cats = {f.category for f in scan(code).findings}
    assert "injection" in cats or "rce" in cats


def test_a_command_or_query_in_a_one_line_string_is_still_code():
    assert any(f.category == "destructive" for f in scan("import os\nos.system('rm -rf /')\n").findings)
    assert any(f.category == "injection"
               for f in scan("def q(cur, uid):\n    cur.execute('SELECT * FROM t WHERE id = ' + uid)\n").findings)
    fstring = "def q(cur, uid):\n    cur.execute(f\"SELECT * FROM users WHERE id = {uid}\")\n"
    assert any(f.category == "injection" for f in scan(fstring).findings)


def test_infrastructure_words_inside_python_strings_or_comments_are_not_infrastructure():
    code = (
        "RULE = r'\\b(SYS_ADMIN|NET_ADMIN|NET_RAW)\\b'\n"
        "HINT = 'Set runAsUser to a non-zero UID; drop NET_RAW capability.'\n"
        "# privileged: true would be flagged in a manifest\n"
        "TITLE = 'Debug server enabled (debug=True)'\n"
    )
    assert scan(code).findings == []


def test_infrastructure_in_a_js_comment_is_not_reported_but_in_a_manifest_it_is():
    comment = '// Terraform: acl = "public-read" -> "private"\nexport const x = 1;\n'
    assert not any(f.category == "iac" for f in scan(comment).findings)
    manifest = "spec:\n  containers:\n    - name: app\n      securityContext:\n        privileged: true\n"
    assert any(f.category == "iac" for f in scan(manifest).findings)


def test_the_f_that_ends_a_word_is_not_an_f_string_prefix():
    tsx = (
        'if (looksSarif) update({ mode: "sarif", sarif: content });\n'
        'else update({ mode: "code", code: content, exampleId: "" });\n'
        "const authorOptions = Array.from(new Set([...AUTHORS, ...authors]));\n"
    )
    assert scan(tsx).findings == []


def test_a_document_is_checked_for_secrets_only():
    prose = (
        "# Notes\n\nA decoded `pickle.loads` gets only SUGGEST_FIX, and `os.system(cmd)` is forbidden.\n\n"
        "```\nexport STRIPE_KEY=" + "sk_live_" + "4eC39HqLyjWDarjtT1zdp7dc\n```\n"
    )
    as_code = scan(prose)
    as_doc = scan(prose, path="docs/NOTES.md")
    assert any(f.category in {"deserialization", "injection"} for f in as_code.findings)
    assert {f.category for f in as_doc.findings} == {"secret"}
    assert as_doc.exposed_secrets
    assert scan("flask==0.12\nrequests==2.19.1\n", path="requirements.txt").findings   # a manifest is not prose
