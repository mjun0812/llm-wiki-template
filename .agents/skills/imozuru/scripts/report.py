#!/usr/bin/env python3
"""抜き書き（extracts.json）が原文どおりかを確かめる。inbox への書き出しは to_inbox.py が受け持つ。

原文を40本落としても、英語の PDF や1時間の字幕のままでは読まれずに終わる。
かといってエージェントが要約すると「早すぎる閉じ」に戻る。間を取るのが Ellis の
extracting＝抜き書き。論点ごとに原文をそのまま切り出して並べ、エージェントが書くのは
見出し・「見つからなかった」・英語の訳だけにする。

言い換えが紛れ込まないよう、抜き書きの文が原文の指定の行にそのまま在るかを機械で確かめる。
1つでも見つからなければ、どれが合わないかを出して終了コード 1 で終わる。

使い方:
    report.py <topic_dir> [--strict-paper-check]

extracts.json の形:
    {"title", "question", "stopped",
     "claims": [{"claim", "status": "根拠あり|一部のみ|根拠なし", "note"?,
                 "quotes": [{"file", "line", "end"?, "text", "ja"?, "mark"?, "context_note"?, "url"?, "origin"?}]}],
     "disagreements"?: [{"topic", "quotes": [{..., "who"}]}],
     "unreached"?: ["..."]}
引用の元のページへのリンクは "url" か、無ければ map.md の「原文（sources/）」の表の「元の URL」か取得の記録（fetch-log.jsonl）から引く。
二次資料から辿った一次出典は "origin"（http(s) の URL か「不明」）か、無ければ取得の記録の origin から引く。
"""

import fnmatch
import json
import re
import sys
import unicodedata
from functools import lru_cache
from pathlib import Path, PureWindowsPath
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _core  # noqa: E402  抜き書きの照合・出典の正規化は他のスクリプトと共有する
import paper_check  # noqa: E402  論文データ整合性ステータス（paper-checks.json）を引用欄へ表示する

# 2026-10-21 まで使っていた状態の言葉。前に書いた extracts.json も読めるよう、新しい言葉に読み替える
OLD_STATUS = {"付いた": "根拠あり", "一部だけ": "一部のみ", "付かなかった": "根拠なし"}

# 前後に見せる行数。抜き書きがどんな流れの中にあったかを、ページの中で開いて確かめられるように。
CONTEXT_LINES = 6

# 負号・数の始まり・語の字の定義は _core.py にある（照合の本体がそこに移ったため）。
# 試験や他の読み手がこの名前で参照するため、別名を残す
MINUS = _core.MINUS
SIGNED_NUMBER = _core.SIGNED_NUMBER
WORD_CHAR = _core.WORD_CHAR
# 照合に落ちたときの案内。行番号のずれと思って行を直しても通らないので、負号の決まりをここで知らせる
MINUS_HINT = ("数で始まる抜き書きは、原文でその直前に負号やダッシュ（-・−・－・–）があれば、その記号ごと写す。"
              "数で始まる箇条書きの項目も「- 」ごと写す（負号と見分けられないため）")


# 出典の正規化は _core.normalize_origin（arXiv・DOI・URL の別の書き方を同じ文字列にする）
normalize_origin = _core.normalize_origin


def norm(s: str) -> str:
    """照合用に空白・改行・箇条書きの印をそろえる（_core.norm_quote）。"""
    return _core.norm_quote(s)


def verify(src_dir: Path, q: dict) -> tuple[bool, list[str], int, int]:
    """抜き書きが原文の指定の行（前後2行の余裕つき）にそのまま在るか。前後の文脈も返す。

    照合の本体は _core.verify_quote_file。ここでは前後の行数を CONTEXT_LINES にして、
    従来の4つ組（成否・前後の行・先頭の行番号・末尾の行番号）に戻す。
    ページに見せる照合のため、「…」の省略の長さは制限しない（strict_omission=False）。
    """
    check = _core.verify_quote_file(src_dir, q, context_lines=CONTEXT_LINES, strict_omission=False)
    return check.ok, check.context, check.c0, check.c1


def _in_order(pieces: list[str], region: str) -> bool:
    """区切りがどれも、前の区切りより後ろに region の中で現れるか（_core.in_order）。"""
    return _core.in_order(pieces, region)


def _after_minus(region: str, at: int) -> bool:
    """region の at の直前（空白を除く）が負号か（_core.after_minus）。"""
    return _core.after_minus(region, at)


# 引用に、元のページへのリンクを付ける（#16・2026-10-25）。元の URL は map.md の「原文（sources/）」の表の「元の URL」の列にある。
# 「ファイル」の列は1つの名前とは限らない。手元の 46 件の調査の map.md には、読点・カンマ・中黒・全角の「／」で並べた行、
# PDF とその文字起こしを a.pdf/.txt や a.pdf / .txt（a.pdf と a.txt の2本）と1つの表記で書いた行、（未読）のような注記、
# sources/ 付き、ワイルドカード（ms-learn-*.md）、ファイル名そのものに入った半角の丸括弧（-r）があった
SOURCE_URL = re.compile(r"https?://[^\s\"'<>|`（）「」、。]+")
NAME_SEP = re.compile(r"[、,，・／]+|\s+")
EXT_ALT = re.compile(r"^(.+?)\.(\w+)((?:/\.\w+)+)$")


def link_url(url) -> str:
    """リンクにしてよい URL だけを返す。http(s) で、ホストがあり、空白・引用符・<> を含まないもの。javascript: などは捨てる"""
    if not isinstance(url, str) or not re.fullmatch(r"https?://[^\s\"'<>]+", url):
        return ""
    try:
        parts = urlsplit(url)
    except ValueError:
        return ""
    return url if parts.scheme in ("http", "https") and parts.netloc else ""


def file_groups(cell: str) -> list[list[str]]:
    """「ファイル」の列の1行を、元の URL と組にする単位（並べた1つ1つ）ごとのファイル名の並びにする。
    a.pdf/.txt は1つの単位で a.pdf と a.txt の2本。/ を含む名前は、下のフォルダの名前かもしれないので全体も残す"""
    s = cell.replace("`", "")
    # 全角の括弧は注記（未読 など）。半角の丸括弧はファイル名に入ることがあるので外さない
    s = re.sub(r"（[^）]*）", " ", s)
    s = re.sub(r"(?<![\w.-])sources/", "", s)
    # 拡張子だけが続く書き方（a.pdf/.txt・a.pdf / .txt・a.pdf・.txt）は、どれも同じ名前の別の拡張子
    s = re.sub(r"\s*[/・、,，]\s*(?=\.\w+(?![\w.]))", "/", s)
    groups = []
    for token in NAME_SEP.split(s):
        m = EXT_ALT.match(token)
        if m:
            names = [f"{m.group(1)}.{m.group(2)}"] + [m.group(1) + e for e in re.findall(r"/(\.\w+)", m.group(3))]
        else:
            names = [token] + (token.split("/") if "/" in token else [])
        names = [n for n in names if re.search(r"\.\w+$", n)]
        if names:
            groups.append(names)
    return groups


def cell_urls(cell: str) -> list[str]:
    return [u for u, _d in paper_check.extract_map_cell_urls(cell) if link_url(u)]


@lru_cache(maxsize=64)
def _source_rows(map_path: str, _mtime: int) -> tuple:
    try:
        text = Path(map_path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ()
    rows = []
    for head in re.finditer(r"^\|[^\n]*\|[ \t]*$", text, re.M):
        cols = [c.strip() for c in head.group(0).strip().strip("|").split("|")]
        if "ファイル" not in cols or "元の URL" not in cols:
            continue
        fi, ui = cols.index("ファイル"), cols.index("元の URL")
        # 見出しの次の行は区切り（|---|）。表が終わる（| で始まらない行）まで読む。
        # 区切りの行と最初の行のあいだに空行を挟んだ map.md があったので、空行は飛ばす
        for line in text[head.end():].lstrip("\n").split("\n")[1:]:
            if not line.strip():
                continue
            if not line.startswith("|"):
                break
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            if len(cells) <= max(fi, ui):
                continue
            groups = file_groups(cells[fi])
            # 「同上」は前の行の URL を引き継がない。手元では、別々の論文が並ぶ行で「URL は log 参照」の注記を繰り返す意味だった
            ordered = [(u, d) for u, d in paper_check.extract_map_cell_urls(cells[ui]) if link_url(u)]
            raw_urls = [u for u, _d in ordered]
            # ファイル群数と出現数が複数で一致するときは重複除去前に位置順で組にする
            if len(groups) > 1 and len(raw_urls) == len(groups):
                rows += [(tuple(g), u) for g, u in zip(groups, raw_urls)]
                continue
            urls = paper_check.deduplicate_map_cell_urls(ordered)
            # URL が1つなら、その行のファイル全部の元。ファイルの単位と同じ数なら順に組にする。
            # 数が合わないときは付けない（違うページへのリンクは、リンクが無いより悪い）
            if len(urls) == 1:
                rows += [(tuple(g), urls[0]) for g in groups]
            elif urls and len(urls) == len(groups):
                rows += [(tuple(g), u) for g, u in zip(groups, urls)]
    return tuple(rows)


@lru_cache(maxsize=64)
def _fetched(log_path: str, _mtime: int) -> tuple[dict, dict]:
    """取得の記録（fetch-log.jsonl）から、取得に成功した原文の URL を引く表を作る。（ファイル名→URL, 保存名→URL）。
    fetch.py は status と sources/ の中の名前を、ほかの取得の道具は result と sources/ 付きの名前を書いていた。
    同じ原文を取り直した行は、あとの行（いちばん新しい取得）を使う"""
    by_file, by_stem = {}, {}
    try:
        lines = Path(log_path).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return by_file, by_stem
    for line in lines:
        try:
            r = json.loads(line)
        except ValueError:
            continue
        if not isinstance(r, dict) or "OK" not in (r.get("status"), r.get("result")):
            continue
        url = link_url(r.get("url"))
        if not url:
            continue
        file = r.get("file")
        if isinstance(file, str) and file:
            file = re.sub(r"^sources/", "", file)
            by_file[file] = by_file[Path(file).name] = url
            by_stem[Path(file).stem] = url
        if isinstance(r.get("name"), str) and r["name"]:
            by_stem[r["name"]] = url
    return by_file, by_stem


# 出典の値に入れない字。fetch.py が記録の時点で断つ範囲と同じ。記録ファイルは手で直せるため、読む側でも見る
_META_UNSAFE = re.compile(r"[\x00-\x1f\x7f-\x9f\u061c\u200b\u200e\u200f\u2028-\u202e\u2060-\u2069\ufeff]")
UNKNOWN_META = "不明"


def safe_origin(value) -> str:
    """一次出典の値を表示してよい形にして返す。http(s) の URL か「不明」だけを通し、ほかは空文字（表示しない）。

    fetch.check_origin と同じ規則にそろえる（スキームの大文字小文字は問わず、範囲外のポートと資格情報つきは通さない）。
    記録は手で書き換えられることがあるため、記録時の検査に頼らず表示の側でも断る。
    """
    if not isinstance(value, str) or _META_UNSAFE.search(value):
        return ""
    value = value.strip()
    if value == UNKNOWN_META:
        return value
    if not re.fullmatch(r"https?://[^\s\"'<>]+", value, re.I):
        return ""
    try:
        parts = urlsplit(value)
        _ = parts.port  # 範囲外のポートは読んだ時点で ValueError になる
    except ValueError:
        return ""
    if parts.scheme.lower() not in ("http", "https") or not parts.hostname:
        return ""
    return "" if parts.username or parts.password else value


@lru_cache(maxsize=64)
def _fetched_origin(log_path: str, _mtime: int) -> tuple[dict, dict]:
    """取得の記録から、原文ごとの一次出典と公開日を引く表を作る。（ファイル名→記録, 保存名→記録）。

    _fetched と違い、url が空の行（ingest.py で元 URL が不明だった取り込み）も対象にする。
    出典は元 URL とは別に記録されるため、url の有無に左右させない。
    """
    by_file, by_stem = {}, {}
    try:
        lines = Path(log_path).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return by_file, by_stem
    for line in lines:
        try:
            r = json.loads(line)
        except ValueError:
            continue
        if not isinstance(r, dict) or "OK" not in (r.get("status"), r.get("result")):
            continue
        # origin・published の無い新しい OK 行も、同じ原文の古い行を打ち消す（一次資料で再取得したら、
        # 先に二次資料として記録した出典を残さない）。info が空でも上書きする
        info = {k: r[k] for k in ("origin", "published") if isinstance(r.get(k), str)}
        file = r.get("file")
        if isinstance(file, str) and file:
            file = re.sub(r"^sources/", "", file)
            by_file[file] = by_file[Path(file).name] = info
            by_stem[Path(file).stem] = info
        if isinstance(r.get("name"), str) and r["name"]:
            by_stem[r["name"]] = info
    return by_file, by_stem


def source_provenance(src_dir: Path, file: str) -> dict:
    """引用の原文について、取得の記録にある一次出典（origin）と公開日（published）を返す。無ければ空の dict。

    返す値は記録のまま。表示に使うときは safe_origin を通す。
    """
    log = Path(src_dir).parent / "fetch-log.jsonl"
    try:
        by_file, by_stem = _fetched_origin(str(log), log.stat().st_mtime_ns)
    except OSError:
        return {}
    for n in (file, Path(file).name):
        if n in by_file:
            return by_file[n]
    return by_stem.get(Path(file).stem, {})


def _same_page(a: str, b: str) -> bool:
    """2つの URL が同じページか。http と https、www、末尾の /、# 以降の違いは同じものとして扱う。
    ポートは別のサーバーを指すため区別する（既定の 80・443 は指定なしと同じ）。"""
    def key(u: str) -> str:
        p = urlsplit(u.strip())
        port = p.port  # 範囲外のポートは ValueError（下で「別のページ」として扱う）
        port_part = f":{port}" if port not in (None, 80, 443) else ""
        return (f"{(p.hostname or '').lower().removeprefix('www.')}{port_part}{p.path.rstrip('/')}"
                + (f"?{p.query}" if p.query else ""))
    try:
        return key(a) == key(b)
    except ValueError:
        return False


def source_url(src_dir: Path, file: str) -> str:
    """引用の原文（sources/ からの相対）の元の URL を引く。見つからなければ空。
    map.md の「原文（sources/）」の表を先に見て、無ければ取得の記録（fetch-log.jsonl）を見る。
    手元では、引用された原文 765 本のうち表から引けるのは 418 本で、取得の記録も見ると 509 本になった。
    表は書き手が整えたものなので、名前がそのまま合う行を表・記録の順に探し、拡張子だけが違う行は最後に表・記録の順に探す"""
    topic = Path(src_dir).parent
    rows, (log_file, log_stem) = (), ({}, {})
    try:
        rows = _source_rows(str(topic / "map.md"), (topic / "map.md").stat().st_mtime_ns)
    except OSError:
        pass
    try:
        log_file, log_stem = _fetched(str(topic / "fetch-log.jsonl"), (topic / "fetch-log.jsonl").stat().st_mtime_ns)
    except OSError:
        pass
    wanted = {file, Path(file).name}
    for names, url in rows:
        if any(n in wanted or ("*" in n and fnmatch.fnmatchcase(Path(file).name, n)) for n in names):
            return url
    for n in (file, Path(file).name):
        if n in log_file:
            return log_file[n]
    # 名前が合う行が無いときだけ、拡張子を除いた名前で照合する。表に a.md と書いて実物は文字起こしの a.txt という行や、
    # 記録には取った a.pdf だけがあって引用は文字起こしの a.txt という行があった
    stem = Path(file).stem
    for names, url in rows:
        if any("*" not in n and Path(n).stem == stem for n in names):
            return url
    return log_stem.get(stem, "")


def _resolve_quote_integrity(
    src_dir: Path, q: dict, *, url: str = "", origin: object = None
) -> tuple[dict | None, str | None, str | None]:
    """引用 1 件のデータ整合性記録・DOI・表示行を返す。対象外（DOI 無し・未登録）なら表示行 None。"""
    topic = Path(src_dir).parent
    sf = q.get("file") if isinstance(q.get("file"), str) else None
    raw_urls = tuple(
        v for v in (q.get("doi"), q.get("origin"), origin, q.get("url"), url)
        if isinstance(v, str) and v.strip()
    )
    dois = paper_check.collect_reference_dois(topic, source_file=sf, raw_urls=raw_urls)
    doi = dois[0] if dois else None
    entry = paper_check.lookup_paper_integrity(topic, source_file=sf, urls=raw_urls)
    if doi is None and isinstance(entry, dict) and isinstance(entry.get("doi"), str) and entry["doi"].strip():
        doi = paper_check.fetch.normalize_doi(entry["doi"])
    if entry is not None:
        return entry, doi, paper_check.format_integrity_line(entry)
    if doi is not None:
        return None, doi, paper_check.format_integrity_line(None)
    if "data_integrity" in q and q["data_integrity"] is not None:
        di = q["data_integrity"]
        return (di if isinstance(di, dict) else None), None, paper_check.format_integrity_line(di)
    return None, None, None


def check(topic: Path, data: dict, *, strict_paper_check: bool = False) -> list[str]:
    """抜き書きを原文と論文データ整合性の記録に照合し、通らない理由を返す。"""
    src = topic / "sources"
    groups = [("claims", c) for c in data["claims"]] + [("dis", d) for d in data.get("disagreements", [])]
    bad, signed_bad = [], False
    for _, g in groups:
        for q in g.get("quotes", []):
            if not verify(src, q)[0]:
                bad.append(f"原文に見つからない抜き書き（言い換えか、行番号のずれ） {q['file']}:{q['line']}「{q['text'][:40]}…」")
                signed_bad = signed_bad or any(SIGNED_NUMBER.match(norm(p)) for p in q["text"].split("…"))
    if bad:
        return bad + ([MINUS_HINT] if signed_bad else [])  # 行番号のずれや言い換えにまで出すと、原因を取り違える

    try:
        for kind, g in groups:
            supported = kind == "claims" and OLD_STATUS.get(g.get("status"), g.get("status")) == "根拠あり"
            for q in g.get("quotes", []):
                url = link_url(q.get("url")) or source_url(src, q["file"])
                origin = q["origin"] if "origin" in q else source_provenance(src, q["file"]).get("origin")
                entry, doi, _ = _resolve_quote_integrity(src, q, url=url, origin=origin)
                if supported and entry is not None and entry.get("status") == paper_check.STATUS_ANOMALY:
                    bad.append("データ整合性に異常がある論文を『根拠あり』の根拠には使えない（該当 claim を除外するか『一部のみ』『根拠なし』へ格下げする） "
                               f"{g.get('claim', '')}: {q['file']} ({paper_check.format_integrity_line(entry)})")
                if strict_paper_check and doi and (entry is None or entry.get("status") not in paper_check.VALID_DECIDED_STATUSES):
                    bad.append(f"未確認の DOI 論文が含まれている（--strict-paper-check） {q['file']}: DOI {doi}")
    except (paper_check.CheckUsageError, OSError) as exc:
        bad.append(f"paper-checks.json を読めない: {exc}")
    return bad


def main() -> int:
    raw_args = sys.argv[1:]
    pos_args = [a for a in raw_args if not a.startswith("-")]
    flags = [a for a in raw_args if a.startswith("-")]
    if len(pos_args) != 1 or any(f != "--strict-paper-check" for f in flags):
        print(__doc__, file=sys.stderr)
        return 2
    topic = Path(pos_args[0]).expanduser()
    data = json.loads((topic / "extracts.json").read_text(encoding="utf-8"))
    bad = check(topic, data, strict_paper_check=bool(flags))
    if bad:
        print("抜き書きの照合に通らない:")
        print("\n".join("  " + b for b in bad))
        return 1
    total = sum(len(g.get("quotes", [])) for g in data["claims"] + data.get("disagreements", []))
    print(f"照合 OK: 抜き書き {total} 件がすべて原文のとおり")
    return 0


if __name__ == "__main__":
    # 抜き書きの頭を出すので、端末の文字コードに無い字（cp932 の à など）で落ちないようにする
    _core.ensure_utf8_stdio()
    sys.exit(main())
