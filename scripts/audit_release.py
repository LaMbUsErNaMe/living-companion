"""Read-only pre-publication scan. Never prints matched secret values.

This is a focused pattern scan, not proof that arbitrary personal data is absent.
It also checks the existing Git history and the built wheel's file list.
"""
import json
from pathlib import Path
import re
import subprocess
import zipfile


ROOT = Path(__file__).resolve().parents[1]
PATTERNS = {
    "access_token": re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9_]{20,}|github_pat_[A-Za-z0-9_]{20,}|sk-[A-Za-z0-9_-]{24,}|AKIA[A-Z0-9]{16})\b"),
    "private_key": re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
    "personal_home_path": re.compile(r"(?i)\b[A-Z]:[\\/]+Users[\\/]+[A-Za-z0-9_.-]+[\\/]"),
    "email_address": re.compile(r"\b[A-Za-z0-9_.+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"),
    "private_lan_address": re.compile(r"\b(?:192\.168\.\d{1,3}\.\d{1,3}|10\.\d{1,3}\.\d{1,3}\.\d{1,3})\b"),
    "google_owner_tracking": re.compile(r"[?&]ouid=\d+"),
}
PRIVATE_PATH = re.compile(r"(?:^|/)(?:\.env$|\.local/|\.venv/|data/)|\.(?:gguf|sqlite3?|jsonl|log)$",re.I)


def git(*args):
    return subprocess.check_output(["git",*args],cwd=ROOT)


def scan(text,source):
    matches = []
    for kind,pattern in PATTERNS.items():
        for match in pattern.finditer(text):
            matches.append({"source":source,"kind":kind,"line":text.count("\n",0,match.start())+1})
    return matches


def main():
    files = sorted(set(git("ls-files","--cached","--others","--exclude-standard","-z").decode().split("\0"))-{ "" })
    report = {"candidate_files":len(files),"findings":[],"private_paths":[],"commits_checked":[],"commit_identity":[],"images_checked":[],"wheels":[]}
    for name in files:
        if PRIVATE_PATH.search(name):
            report["private_paths"].append(name)
        raw = (ROOT/name).read_bytes()
        if name.lower().endswith((".jpg",".png",".webp")):
            report["images_checked"].append(name)
            # Catches plaintext metadata, not visual content or arbitrary encoded data.
            report["findings"] += scan(raw.decode("latin-1"),name+":binary-metadata")
        if b"\x00" not in raw and not name.lower().endswith((".jpg",".png",".webp")):
            report["findings"] += scan(raw.decode("utf-8",errors="replace"),name)
    for commit in git("rev-list","--all").decode().splitlines():
        report["commits_checked"].append(commit)
        author,email = git("show","-s","--format=%an%x09%ae",commit).decode().strip().split("\t")
        report["commit_identity"].append({"commit":commit[:8],"author_is_public_alias":author in {"Silly","LaMbUsErNaMe"},"email_is_github_noreply":email.endswith("@users.noreply.github.com")})
        if not email.endswith("@users.noreply.github.com"):
            report["findings"].append({"source":commit[:8]+":author","kind":"personal_commit_email","line":1})
        for name in git("ls-tree","-r","--name-only",commit).decode().splitlines():
            if PRIVATE_PATH.search(name):
                report["private_paths"].append(commit[:8]+":"+name)
            raw = git("show",commit+":"+name)
            if b"\x00" not in raw:
                report["findings"] += scan(raw.decode("utf-8",errors="replace"),commit[:8]+":"+name)
    for wheel in (ROOT/".local"/"wheels").glob("*.whl"):
        with zipfile.ZipFile(wheel) as archive:
            names = archive.namelist()
            report["wheels"].append({"name":wheel.name,"files":len(names),"private_paths":[n for n in names if PRIVATE_PATH.search(n)],"has_required_assets":all("companion/static/"+n in names for n in ("app.js","style.css","aero.css","theme.js","lumo-brand.png","lumo-icon.png","mira.png","lev.png","elina.png"))})
    print(json.dumps(report,ensure_ascii=False,indent=2))
    (ROOT/".local").mkdir(exist_ok=True)
    (ROOT/".local"/"release-audit.json").write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
    return bool(report["findings"] or report["private_paths"] or any(w["private_paths"] or not w["has_required_assets"] for w in report["wheels"]))


if __name__ == "__main__":
    raise SystemExit(main())
