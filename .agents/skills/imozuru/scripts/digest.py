#!/usr/bin/env python3
"""調べ終えたあとの解説（digest.json）の照合と、検索の記録（queries.jsonl）への追加。

照合に通った解説を inbox の調査メモにするのは to_inbox.py が受け持つ。

抜き書き（report.py）は原文を切り出して並べるだけで、その分野を知らない人には
読む順も言葉の意味も分からない。詳細レポートは、止めたあとに初めて解説を書く場所で、
読み手の水準ごとに Lv1（前提知識ゼロ）・Lv2（近い分野を知っている）・Lv3（この分野の専門）の3編を分けて置く。
要約を止めていたのは早すぎる閉じ（Kuhlthau 1991）を避けるためなので、調べを止めた後なら書いてよい。

解説の1文ごとに、原文からそのまま切り出した文（ファイル・行）を根拠として付ける。
根拠は report.py と同じ照合にかけ、1つでも合わない・根拠の無い文があれば終了コード 1 で終わる。

使い方:
    digest.py add <topic_dir> [--round N] [--by 誰]  … 標準入力の JSON を queries.jsonl に足す
        JSON は記録の配列: [{"query", "method"?, "round"?, "by"?, "route"?, "deadends"?,
                            "hits": [{"title", "url", "also"?}]}]
        route は探索ルートの id、deadends は探したが無かった場所 [{"where", "query"?, "note"?}]。
        どちらも記載されたときだけ保存し、調査記録に添える
        --round・--by は、記録に無いときの既定値
    digest.py <topic_dir> [--strict-paper-check]  … digest.json の引用を原文と照合する

digest.json の形:
    {"title", "question", "stopped",
     "claims"?: [{"claim", "status": "根拠あり|一部のみ|根拠なし"}],
     "levels": {"lv1": 編, "lv2": 編, "lv3": 編},
     "people_places": [文], "unresolved": ["..."]}
    編 = {"summary": [文], "terms": [{"term", "sentences": [文]}], "answers": [{"claim", "sentences": [文]}],
          "quiz"?: [{"q", "answer": [文]}]}
    文 = {"text", "quotes": [{"file", "line", "end"?, "text"}]}
"""

import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _core  # noqa: E402  URL の鍵は chain.py・corpus.py と同じ関数で作る
import paper_check  # noqa: E402  論文データ整合性（paper-checks.json）の異常ブロックと厳格検査に使う
import report  # noqa: E402  照合は抜き書きと同じものを使う

QUERIES = "queries.jsonl"
# 水準ごとに、読み手が知りたいことが違う。Lv1 は何が起きているか、Lv2 は仕組み、
# Lv3 は仕組みを知っている人が次に知りたいこと（通説の修正・未決着・手法と数値・出典の食い違い）
LEVELS = (("lv1", "Lv1", "前提知識が無い人向け"),
          ("lv2", "Lv2", "近い分野を知っている人向け"),
          ("lv3", "Lv3", "この分野を専門にする人向け"))


def append_records(topic: Path, records: list[dict]) -> int:
    """検索の記録を queries.jsonl の末尾に足す。足した件数を返す。"""
    topic.mkdir(parents=True, exist_ok=True)
    # 複数のプロセス（chain.py の --log と digest.py add）が同時に追加しても、行が混ざらないようロックの下で書く。
    # symlink の queries.jsonl には書かない（OSError）
    _core.locked_append_jsonl_batch(topic / QUERIES, records)
    return len(records)


def normalize_record(r: dict, round_: int | None, by: str | None) -> dict:
    """形を確かめてそろえる。query と hits が無い記録は受け付けない（空振りは hits を空の配列で書く）。"""
    if not isinstance(r, dict) or not isinstance(r.get("query"), str) or not r["query"].strip():
        raise ValueError(f"query の無い記録: {json.dumps(r, ensure_ascii=False)[:80]}")
    hits = r.get("hits")
    if not isinstance(hits, list):
        raise ValueError(f"hits が配列でない（空振りは []）: {r['query']}")
    out_hits = []
    for h in hits:
        if not isinstance(h, dict) or not isinstance(h.get("url"), str):
            raise ValueError(f"url の無いヒット: {r['query']}")
        hit = {"title": str(h.get("title") or ""), "url": h["url"]}
        if h.get("also"):
            hit["also"] = [str(u) for u in h["also"]]
        out_hits.append(hit)
    rnd = r.get("round", round_)
    if type(rnd) is not int:
        raise ValueError(f"周（round）が整数でない: {r['query']}")
    out = {"round": rnd, "by": str(r.get("by") or by or "不明"),
           "method": str(r.get("method") or "WebSearch"), "query": r["query"], "hits": out_hits}
    # route・deadends は任意。無い記録のキーは増やさず、従来の queries.jsonl と同じ形に保つ
    if r.get("route") is not None:
        if not isinstance(r["route"], str):
            raise ValueError(f"route が文字列でない: {r['query']}")
        if r["route"].strip():
            out["route"] = r["route"].strip()
    if r.get("deadends") is not None:
        out["deadends"] = normalize_deadends(r["deadends"], r["query"])
    return out


def normalize_deadends(raw, query: str) -> list[dict]:
    """行き止まり（探したが無かった場所）の形を検査する。where が空の要素や、文字列でない項目は受け付けない。

    黙って捨てると「探したのに記録が残らない」になり、後から同じ場所をまた探す無駄が出るため、型の誤りはエラーにする。
    """
    if not isinstance(raw, list):
        raise ValueError(f"deadends が配列でない: {query}")
    out = []
    for d in raw:
        if not isinstance(d, dict):
            raise ValueError(f"deadends の要素がオブジェクトでない: {query}")
        for key in ("where", "query", "note"):
            if d.get(key) is not None and not isinstance(d[key], str):
                raise ValueError(f"deadends の {key} が文字列でない: {query}")
        if not str(d.get("where") or "").strip():
            raise ValueError(f"deadends の where が空: {query}")
        out.append({"where": d["where"], "query": d.get("query") or "", "note": d.get("note") or ""})
    return out


def url_key(url: str) -> str:
    """照合用に URL をそろえる。_core.normalize_url_key に任せる（chain.py・corpus.py と同じ鍵になる）。

    http と https、www、既定ポート、末尾の /、#以降、追跡用パラメータ、arXiv の abs／pdf／バージョン、DOI の URL の違いは
    同じものとして扱う。読めない値は、前後の空白を外した文字列のまま返して落とさない。
    """
    return _core.normalize_url_key(url, strict=False)


def load_jsonl(path: Path) -> list[dict]:
    """JSONL のオブジェクトの行を読む。壊れた行（JSON でない・UTF-8 でない・オブジェクトでない）は飛ばす。

    追記の途中で落ちた半端な 1 行や、手で直したときの誤りで、記録の全体を読めなくしないため。
    飛ばした行の番号は標準エラーへ知らせる（黙って捨てない）。
    """
    if not path.is_file():
        return []
    rows = []
    skipped: list[int] = []
    for number, raw in enumerate(path.read_bytes().split(b"\n"), start=1):
        if not raw.strip():
            continue
        try:
            row = json.loads(raw.rstrip(b"\r").decode("utf-8"))
        except ValueError:  # JSON の誤りも UnicodeDecodeError も ValueError の仲間
            skipped.append(number)
            continue
        if isinstance(row, dict):
            rows.append(row)
        else:
            skipped.append(number)
    if skipped:
        shown = ",".join(map(str, skipped[:10])) + ("…" if len(skipped) > 10 else "")
        print(f"警告: {path.name} の {len(skipped)} 行を読めず飛ばした（行 {shown}）", file=sys.stderr)
    return rows


def sentence_problems(src: Path, where: str, sentences) -> list[str]:
    """文の並びを照合する。根拠の無い文・原文に無い引用を、場所つきで返す。"""
    bad = []
    if not isinstance(sentences, list) or not sentences:
        return [f"{where}: 文が無い"]
    for i, s in enumerate(sentences, 1):
        if not isinstance(s, dict) or not isinstance(s.get("text"), str) or not s["text"].strip():
            bad.append(f"{where} {i}文目: text が無い")
            continue
        quotes = s.get("quotes")
        if not isinstance(quotes, list) or not quotes:
            bad.append(f"{where} {i}文目「{s['text'][:30]}」: 根拠の引用が無い")
            continue
        for q in quotes:
            if not isinstance(q, dict) or not report.verify(src, q)[0]:
                loc = f"{q.get('file')}:{q.get('line')}" if isinstance(q, dict) else "?"
                bad.append(f"{where} {i}文目「{s['text'][:30]}」: 原文に見つからない引用 {loc}")
    return bad


CLAIM_STATUS = ("根拠あり", "一部のみ", "根拠なし")


def _iter_cited_quotes(data: dict):
    levels = data.get("levels") or {}
    for key, name, _ in LEVELS:
        lv = levels.get(key)
        if not isinstance(lv, dict):
            continue
        for i, s in enumerate(lv.get("summary") or [], 1):
            if isinstance(s, dict):
                for q in s.get("quotes") or []:
                    yield f"{name}の要旨 {i}文目", q
        for t in lv.get("terms") or []:
            if isinstance(t, dict):
                for i, s in enumerate(t.get("sentences") or [], 1):
                    if isinstance(s, dict):
                        for q in s.get("quotes") or []:
                            yield f"{name}の用語「{t.get('term')}」 {i}文目", q
        for a in lv.get("answers") or []:
            if isinstance(a, dict):
                for i, s in enumerate(a.get("sentences") or [], 1):
                    if isinstance(s, dict):
                        for q in s.get("quotes") or []:
                            yield f"{name}の論点「{a.get('claim')}」 {i}文目", q
        for qz in lv.get("quiz") or []:
            if isinstance(qz, dict):
                for i, s in enumerate(qz.get("answer") or [], 1):
                    if isinstance(s, dict):
                        for q in s.get("quotes") or []:
                            yield f"{name}の問い「{str(qz.get('q') or '')[:20]}」の答え {i}文目", q
    for i, s in enumerate(data.get("people_places") or [], 1):
        if isinstance(s, dict):
            for q in s.get("quotes") or []:
                yield f"人物と媒体 {i}文目", q


def check(topic: Path, data: dict, *, strict_paper_check: bool = False) -> list[str]:
    src = topic / "sources"
    bad = []
    levels = data.get("levels") or {}
    for key, name, _ in LEVELS:
        lv = levels.get(key)
        if not isinstance(lv, dict):
            bad.append(f"{name}が無い")
            continue
        bad += sentence_problems(src, f"{name}の要旨", lv.get("summary"))
        for t in lv.get("terms") or []:
            bad += sentence_problems(src, f"{name}の用語「{t.get('term')}」", t.get("sentences"))
        for a in lv.get("answers") or []:
            bad += sentence_problems(src, f"{name}の論点「{a.get('claim')}」", a.get("sentences"))
        # 確かめる問いの答えも解説と同じく原文で裏づける。問いの文そのものは論点の答えを含まないので照合しない
        for q in lv.get("quiz") or []:
            if not isinstance(q, dict) or not str(q.get("q") or "").strip():
                bad.append(f"{name}の問い: q が無い")
                continue
            bad += sentence_problems(src, f"{name}の問い「{q['q'][:20]}」の答え", q.get("answer"))
    for c in data.get("claims") or []:
        if not isinstance(c, dict) or report.OLD_STATUS.get(c.get("status"), c.get("status")) not in CLAIM_STATUS:
            bad.append(f"論点の状態は {'・'.join(CLAIM_STATUS)} のどれか: {json.dumps(c, ensure_ascii=False)[:60]}")
    if data.get("people_places"):
        bad += sentence_problems(src, "人物と媒体", data["people_places"])
    if not bad:
        try:
            for where, q in _iter_cited_quotes(data):
                if not isinstance(q, dict) or not isinstance(q.get("file"), str):
                    continue
                url = report.link_url(q.get("url")) or report.source_url(src, q["file"])
                origin = q["origin"] if "origin" in q else report.source_provenance(src, q["file"]).get("origin")
                raw_urls = tuple(
                    v for v in (q.get("doi"), q.get("origin"), origin, q.get("url"), url)
                    if isinstance(v, str) and v.strip()
                )
                dois = paper_check.collect_reference_dois(topic, source_file=q["file"], raw_urls=raw_urls)
                entry, resolved_doi, _ = report._resolve_quote_integrity(src, q, url=url, origin=origin)
                doi = resolved_doi or (dois[0] if dois else None)
                if entry is not None and entry.get("status") == paper_check.STATUS_ANOMALY:
                    bad.append(
                        f"{where}: データ整合性に異常がある論文を解説の根拠に使えない（{q['file']}: "
                        f"{paper_check.format_integrity_line(entry)}）"
                    )
                elif strict_paper_check and doi and (entry is None or entry.get("status") not in paper_check.VALID_DECIDED_STATUSES):
                    bad.append(f"{where}: 未確認の DOI 論文 {doi} が含まれている（--strict-paper-check）")
        except (paper_check.CheckUsageError, OSError) as exc:
            bad.append(f"paper-checks.json を読めない: {exc}")
    return bad


def add(argv: list[str]) -> int:
    topic = Path(argv[0]).expanduser()
    round_, by = None, None
    rest = argv[1:]
    while rest:
        flag = rest.pop(0)
        if flag == "--round" and rest and re.fullmatch(r"[0-9]+", rest[0]):
            round_ = int(rest.pop(0))
        elif flag == "--by" and rest:
            by = rest.pop(0)
        else:
            print(f"分からない指定: {flag}", file=sys.stderr)
            return 2
    try:
        raw = json.loads(sys.stdin.read() or "[]")
        records = [normalize_record(r, round_, by) for r in (raw if isinstance(raw, list) else [raw])]
    except ValueError as e:  # 壊れた JSON も ValueError
        print(f"足せなかった: {e}", file=sys.stderr)
        return 1
    topic.mkdir(parents=True, exist_ok=True)
    n = append_records(topic, records)
    print(f"{n}本を {topic / QUERIES} に足した（ヒット {sum(len(r['hits']) for r in records)}件）")
    return 0


def main() -> int:
    args = sys.argv[1:]
    if not args:
        print(__doc__, file=sys.stderr)
        return 2
    if args[0] == "add" and len(args) >= 2:
        return add(args[1:])
    pos_args = [a for a in args if not a.startswith("-")]
    flags = [a for a in args if a.startswith("-")]
    if len(pos_args) != 1 or any(f != "--strict-paper-check" for f in flags):
        print(__doc__, file=sys.stderr)
        return 2
    topic = Path(pos_args[0]).expanduser()
    data = json.loads((topic / "digest.json").read_text(encoding="utf-8"))
    bad = check(topic, data, strict_paper_check=bool(flags))
    if bad:
        print("根拠の照合に通らない文がある（根拠が無いか、引用が原文と合わない）:")
        print("\n".join("  " + b for b in bad))
        if any("原文に見つからない引用" in b for b in bad):
            print(report.MINUS_HINT)
        return 1
    print("照合 OK: 解説の文がすべて原文の引用を持つ")
    return 0


if __name__ == "__main__":
    _core.ensure_utf8_stdio()
    sys.exit(main())
