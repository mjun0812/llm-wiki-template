#!/usr/bin/env python3
"""調査の成果を、照合に通ったものだけ inbox へ Markdown で書き出す。

書き出すもの:
    <今日>_<話題>.md          … 調査メモ。digest.json の解説と extracts.json の抜き書き
    <今日>_<話題>-insight.md  … 統合した洞察。article.md があるとき（Gear 3）だけ
    <公開日>_<話題>-<原文>.md … 上の2つが引用した原文。本文に出所の frontmatter を付ける

使い方:
    to_inbox.py <topic_dir> <inbox_dir> --model <自分のモデル名> [--force]
        書き出し先に同名のファイルがあるときは、何も書かずに止まる。--force で上書きする
"""

import argparse
import json
import re
import sys
import unicodedata
from datetime import date, datetime
from pathlib import Path
from urllib.parse import urljoin

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _core  # noqa: E402
import article  # noqa: E402
import digest  # noqa: E402
import ledger  # noqa: E402
import report  # noqa: E402

# Markdown の画像と、README などの HTML の <img>・<source>
LOCAL_IMAGE = re.compile(r"""(!\[[^\]\n]*\]\(|<(?:img|source)\b[^>]*?\s(?:src|srcset)=["'])(?!https?://|data:)([^)"'\s]+)""")
# map.md の「論文・資料」の欄の先頭に付く種類のマークと補足（references/gear1.md）
TITLE_MARKS = re.compile(r"^〔[^〕]*〕\s*(?:(?:作例あり|測定あり|AI 補助|宣伝あり|自動字幕|（[^）]*）)\s*)*")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("topic", type=Path)
    parser.add_argument("inbox", type=Path)
    parser.add_argument("--model", required=True)
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()
    topic = args.topic.expanduser().resolve()

    dig = json.loads((topic / "digest.json").read_text(encoding="utf-8"))
    ext = json.loads((topic / "extracts.json").read_text(encoding="utf-8"))
    bad = report.check(topic, ext) + digest.check(topic, dig)
    has_article = (topic / article.ARTICLE_FILE).is_file()
    if has_article:
        bad += article.check_article(topic)["errors"]
    if bad:
        print("照合に通らないため書き出さない:\n" + "\n".join("  " + b for b in bad))
        return 1

    today = date.today().isoformat()
    slug = slugify(topic.name)
    sources = Sources(topic, slug, today)
    meta = {"created": today, "updated": today, "model": args.model}
    files = {f"{today}_{slug}.md": frontmatter({"title": dig["title"], **meta}) + memo(topic, dig, ext, sources)}
    if has_article:
        files[f"{today}_{slug}-insight.md"] = (
            frontmatter({"title": f"{dig['title']}の洞察", **meta}) + insight(topic, sources))
    files |= sources.files()

    existing = [name for name in files if (args.inbox / name).exists()]
    if existing and not args.force:
        print("同名のファイルがあるため書き出さない（--force で上書き）:\n" + "\n".join("  " + n for n in existing))
        return 1
    for name, text in files.items():
        (args.inbox / name).write_text(text, encoding="utf-8")
        print(f"→ {args.inbox / name}")
    return 0


class Sources:
    """引用された原文と、その書き出し先の名前・出所。"""

    def __init__(self, topic: Path, slug: str, today: str):
        self.src = topic / "sources"
        self.slug, self.today = slug, today
        self.fetched = {re.sub(r"^sources/", "", r["file"]): r
                        for r in digest.load_jsonl(topic / "fetch-log.jsonl") if r.get("status") == "OK" and r.get("file")}
        self.titles = {}
        for row in re.findall(r"^\|(.+)\|[ \t]*$", (topic / "map.md").read_text(encoding="utf-8"), re.M):
            title, files, *_ = [c.strip() for c in row.split("|")] + [""]
            for name in (n for group in report.file_groups(files) for n in group):
                self.titles[name] = TITLE_MARKS.sub("", title)
        self.cited: dict[str, dict] = {}

    def cite(self, file: str) -> dict:
        if file not in self.cited:
            body = (self.src / file).read_text(encoding="utf-8", errors="replace")
            published = str(self.fetched.get(file, {}).get("published") or "")
            created = published if re.fullmatch(r"\d{4}-\d{2}-\d{2}", published) else self.today
            self.cited[file] = {
                "body": body, "title": self.titles.get(file) or Path(file).stem,
                "created": created, "published": published if published != report.UNKNOWN_META else "",
                "url": report.source_url(self.src, file),
                "name": f"{created}_{self.slug}-{slugify(str(Path(file).with_suffix('')))}.md"}
        return self.cited[file]

    def files(self) -> dict[str, str]:
        out = {}
        for file, s in self.cited.items():
            at = self.fetched.get(file, {}).get("at")
            head = frontmatter({
                "title": s["title"], "created": s["created"], "updated": self.today, "source_url": s["url"],
                "retrieved_at": datetime.fromisoformat(at).astimezone().isoformat(timespec="seconds") if at else "",
                "published_at": s["published"], "extractor": "imozuru"})
            # 相対パスの画像は、原文だけを移すとリンク切れになり、sources/ の画像リンク検査で止まる
            body = LOCAL_IMAGE.sub(lambda m: m[1] + urljoin(s["url"], m[2]), s["body"]) if s["url"] else s["body"]
            out[s["name"]] = head + body.rstrip() + "\n"
        return out

    def credit(self, q: dict) -> str:
        """引用の出所。原文のファイル・元のページ・一次出典・論文データ整合性を並べる。"""
        s = self.cite(q["file"])
        url = report.link_url(q.get("url")) or s["url"]
        origin = q["origin"] if "origin" in q else report.source_provenance(self.src, q["file"]).get("origin")
        shown = report.safe_origin(origin)
        parts = [f"[{escape(s['title'])}]({s['name']})"]
        if url:
            parts.append(f"[元のページ](<{url}>)")
        if shown and not (url and report._same_page(shown, url)):
            parts.append(f"一次出典: {shown if shown == report.UNKNOWN_META else f'<{shown}>'}")
        integrity = report._resolve_quote_integrity(self.src, q, url=url, origin=origin)[2]
        return "、".join(parts + [escape(v) for v in (integrity, q.get("mark"), q.get("context_note")) if v])


class Footnotes:
    def __init__(self, sources: Sources):
        self.sources = sources
        self.numbers: dict[str, int] = {}

    def ref(self, q: dict) -> str:
        note = f"「{escape(q['text'])}」 — {self.sources.credit(q)}"
        return f"[^{self.numbers.setdefault(note, len(self.numbers) + 1)}]"

    def sentences(self, sentences: list[dict]) -> str:
        return "".join(s["text"] + "".join(dict.fromkeys(self.ref(q) for q in s["quotes"])) for s in sentences)

    def definitions(self) -> str:
        return "\n".join(f"[^{n}]: {note}" for note, n in self.numbers.items())


def memo(topic: Path, dig: dict, ext: dict, sources: Sources) -> str:
    notes = Footnotes(sources)
    out = [f"# {dig['title']}", f"- 調べたこと: {dig['question']}\n- 調査を区切った理由: {dig['stopped']}"]
    for key, _, reader in digest.LEVELS:
        level = dig["levels"][key]
        out += [f"## 解説: {reader}", notes.sentences(level["summary"])]
        if level.get("terms"):
            out += ["### 用語", "\n".join(f"- **{t['term']}**: {notes.sentences(t['sentences'])}" for t in level["terms"])]
        for a in level.get("answers") or []:
            out += [f"### {a['claim']}", notes.sentences(a["sentences"])]
        if level.get("quiz"):
            out += ["### 理解の確認", "\n".join(f"- {q['q']}\n  - {notes.sentences(q['answer'])}" for q in level["quiz"])]

    out.append("## 論点ごとの抜き書き")
    for c in ext["claims"]:
        out.append(f"### {c['claim']}（{report.OLD_STATUS.get(c['status'], c['status'])}）")
        out += [c["note"]] if c.get("note") else []
        out += [excerpt(q, sources) for q in c.get("quotes", [])]
    if ext.get("disagreements"):
        out.append("## 資料の食い違い")
        for d in ext["disagreements"]:
            out += [f"### {d['topic']}", *(excerpt(q, sources) for q in d.get("quotes", []))]

    if dig.get("people_places"):
        out += ["## 主な人物と媒体", notes.sentences(dig["people_places"])]
    unresolved = dict.fromkeys((dig.get("unresolved") or []) + (ext.get("unreached") or []))
    if unresolved:
        out += ["## 未解決・届かなかったもの", "\n".join(f"- {u}" for u in unresolved)]
    deadends = [f"- {d['where']}（検索語「{d.get('query') or r['query']}」）" + (f": {d['note']}" if d.get("note") else "")
                for r in digest.load_jsonl(topic / digest.QUERIES) for d in r.get("deadends", [])]
    if deadends:
        out += ["## 探したが見つからなかった場所", "\n".join(deadends)]
    return "\n\n".join([*out, notes.definitions()]) + "\n"


def excerpt(q: dict, sources: Sources) -> str:
    lines = [f"**{escape(q['who'])}**"] if q.get("who") else []
    lines.append(escape(q["text"]))
    if q.get("ja"):
        lines.append(f"訳: {q['ja']}")
    return "\n>\n".join(f"> {line}" for line in [*lines, f"— {sources.credit(q)}"])


def insight(topic: Path, sources: Sources) -> str:
    """article.md の事実の ID を、抜き書きの脚注に置き換える。"""
    notes = Footnotes(sources)
    facts = ledger.active_facts(topic)
    text = re.sub(r"<!--.*?-->\n?", "", (topic / article.ARTICLE_FILE).read_text(encoding="utf-8"), flags=re.S)
    return article.CITATION.sub(lambda m: notes.ref(facts[m[1]]), text).rstrip() + "\n\n" + notes.definitions() + "\n"


def escape(text: str) -> str:
    """原文の文字列を、Markdown として解釈されない1行にする。"""
    line = re.sub(r"([\\`*_\[\]<>~$])", r"\\\1", " ".join(text.split()))
    return re.sub(r"^(\d*)([#+.)-])", r"\1\\\2", line)


def slugify(name: str) -> str:
    """scripts/web-to-markdown.mjs の slugFromTitle と同じ字を除く。"""
    return re.sub(r"[-\s]+", "-", re.sub(r"[/\\:*?\"<>|#%&()\[\]{}!]", " ", unicodedata.normalize("NFKC", name))).strip("-")


def frontmatter(fields: dict[str, str]) -> str:
    # JSON の文字列は YAML の二重引用符の文字列としても読める
    return "---\n" + "".join(f"{k}: {json.dumps(v, ensure_ascii=False)}\n" for k, v in fields.items() if v) + "---\n\n"


if __name__ == "__main__":
    _core.ensure_utf8_stdio()
    sys.exit(main())
