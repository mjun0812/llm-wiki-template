# llm-wiki-template

メモの整理とwiki化をLLM (Claude Codeなどのcoding agent) に任せるリポジトリのテンプレート。
人間は雑にメモを置くだけで、原資料の整備と知識ベースの維持はLLMが行う。

## 基本運用

1. 人間は `inbox/` に雑にメモを置く。
2. LLMが `inbox-to-sources` skill で `sources/{category}/` に原資料を移す。
3. LLMが `source-to-wiki` skill で `wiki/` を更新する。
4. LLMが `wiki/index.md` と `wiki/changelog.md` を更新する。
5. 人間が対象を指定したときだけ、LLMが `source-to-html` skill で `html/` にリッチ表現のHTML版wikiページを生成する。

`sources/` は原資料層としてfrontmatter以外の編集を禁止し、整理と要約はすべて `wiki/` 側で行う。
運用ルールの詳細は `AGENTS.md` を参照。

## Structure

- `inbox/` — 未処理メモの投入箱
- `sources/` — 原資料。カテゴリ別サブディレクトリに `YYYY-MM-DD_slug.md` で保存
- `wiki/` — LLMが維持する知識ベース (`index.md` で索引、`changelog.md` で履歴)
- `html/` — LLMが生成するHTML版wiki。ローカルでブラウザ表示する前提で、知識の正本はMarkdown側
- `_template/` — テンプレート (`source.md` / `wiki.md` / `wiki-page.html`)
- `scripts/` — 検証スクリプト
- `.agents/skills/` — local skill

## Skills

- `research-to-inbox`は`mjun-research`で調べた内容を出典付きのメモにまとめ、`inbox/`に保存する。`--dry-run`では調査計画だけを返す。検索や保存はしない。
- `web-to-inbox` — 公開WebページのURLを `scripts/web-to-markdown.mjs` でMarkdown化してinboxに保存する
- `inbox-to-sources` — inboxのメモをsourcesへ取り込む
- `source-to-wiki` — sourcesの原資料からwikiを更新する
- `source-to-html` — sourcesとwikiからリッチ表現のHTML版wikiページを生成する (対象未指定なら基準を満たすテーマを自動選定)
- `wiki-maintenance` — 既存wikiの整理、統合、推敲
- [`wiki-eval`](https://github.com/mjun0812/skills/tree/main/skills/research/wiki-eval)はWikiを使った質問応答を評価する。検索結果、出典、複数ページの情報のまとめ方、根拠が足りないときの回答を採点する。
- `html-maintenance` — 既存HTMLページの陳腐化検出、再生成、索引整理
- `source-maintenance` — sources配下の配置とfrontmatterの点検
- `template-sync`は元のテンプレートの更新を確認し、選んだ変更をファイル単位で取り込む。`--dry-run`では更新候補を表示する。
- [`mjun-research`](https://github.com/mjun0812/skills/tree/main/skills/research/mjun-research)は公開資料の調査と検証に使う。単独で使うと、調査結果を回答として返す。
- [`japanese-writing`](https://github.com/mjun0812/skills/tree/main/skills/writing/japanese-writing)はWiki本文や調査メモの執筆と推敲に使う

`mjun-research`、`japanese-writing`、`wiki-eval`は[mjun0812/skills](https://github.com/mjun0812/skills)から購読する。
`skills-lock.json`で取得元のコミットと内容のハッシュを固定し、スキル本体はGitの管理対象から外している。

新しいworktreeを作ったときや`skills-lock.json`が変わったときは`mise run install-skills`を実行する。
CodexとClaude Codeは`.agents/skills/`に復元した同じファイルを読む。
手動で更新するときは`mise exec -- skills update -p <スキル名>`を実行し、`skills-lock.json`の差分を確認してコミットする。

[Update subscribed skills](.github/workflows/update-skills.yml)が毎週月曜の6時17分(JST)に購読中のスキルを確認する。既定ブランチから手動でも実行できる。
PRの対象は`skills-lock.json`の差分だけとする。更新があればPRを作成し、同じPRが開いていれば更新する。マージは手動で行う。

PRを自動作成するには、GitHubのSettings → Actions → General → Workflow permissionsで「Allow GitHub Actions to create and approve pull requests」を有効にする。

## Scripts

検証スクリプトは `scripts/` 以下に配置する。

- `check_sources.py`
  - 対象: `sources/**/*.md`
  - 概要: `sources/` 以下のMarkdownが `_template/source.md` のfrontmatterとファイル名規約を満たしているか検査する。
  - メモ: `model` と Web取り込み由来のprovenance key (`source_url` / `canonical_url` / `retrieved_at` / `published_at` / `author` / `extractor`) を任意frontmatterとして保持できる。
  - 自動修正: なし
- `check_image_links.py`
  - 対象: 既定では `sources/**/*.md`
  - 概要: Markdown画像リンクとObsidian画像リンクのうち、ローカル画像ファイルを指すリンク先が存在するか、URLエンコードやスペースを含まない正規化済みのパスになっているかを検査する。外部URL、画像以外のリンク、fenced code block内のリンクは対象外。
  - 自動修正: `--fix` でローカル画像リンクをURLデコードし、リンクと画像ファイル名のスペースをアンダースコアに置換し、それでも存在しない画像リンクを削除
- `check_wiki_links.py`
  - 対象: 既定では `wiki/**/*.md`
  - 概要: Wikiページが `wiki/index.md` からリンクされているか、ローカルリンクの参照先が存在するか、リンクテキストがファイル名由来の強調に化けていないかを検査する。画像リンクは `check_image_links.py` が担当するため対象外。
  - メモ: `--check-unreferenced` を付けると、どのWikiページからも参照されていない `sources/` のメモを報告する。原資料の一覧ページを置いて全メモを網羅する運用のときだけ使う。
  - 自動修正: なし
- `check_html.py`
  - 対象: 既定では `html/**/*.html`
  - 概要: HTML版wikiページがテンプレート規約を満たしているか検査する。テンプレートのCSSと実行ブロックの一致、iframeとテンプレート外の外部リソースの禁止、サイドバーとページ内リンク、由来meta (`wiki-source`) の宣言、ローカルリンクの存在を確認する。由来metaと参照先Markdownの `updated` がずれた陳腐化は警告として報告し、commitはブロックしない。
  - メモ: `html/index.html` は由来metaの宣言を免除される。`--candidates` を付けると、lintの代わりにHTML生成基準 (参照sourcesが3件以上、または本文合計30KB以上。基準値はスクリプト冒頭の定数) を満たすwikiページを `missing` / `stale` / `current` の状態付きで一覧する。
  - 自動修正: なし
- `web-to-markdown.mjs`
  - 対象: 公開WebページのURL
  - 概要: webforaiで本文を抽出してMarkdown化し、`inbox/` に保存する。記事中の画像は `inbox/images/` へローカル保存してリンクを相対パスへ書き換える。本文の要約・翻訳・推敲はせず、`source_url` などのprovenance frontmatterを付与する。実行は `node scripts/web-to-markdown.mjs <URL>`。Agent向けに `--json` でJSONを返す。オプションは `--help` を参照。
  - 依存: `package.json` の `webforai` (`npm install` で導入)

検証スクリプト (`check_*.py`) は、引数なしでは既定の対象を検査する。
ファイルまたはディレクトリを引数に渡すと、その範囲だけを検査する。

### Lintルール

| コード    | スクリプト             | ルール                      | 内容                                                                                          |
| --------- | ---------------------- | --------------------------- | --------------------------------------------------------------------------------------------- |
| `SRC001`  | `check_sources.py`     | `missing-frontmatter`       | frontmatterが `---` で始まっていない。                                                        |
| `SRC002`  | `check_sources.py`     | `unterminated-frontmatter`  | frontmatterの終了区切り `---` がない。                                                        |
| `SRC003`  | `check_sources.py`     | `missing-required-key`      | `_template/source.md` にある必須キーがない。                                                  |
| `SRC004`  | `check_sources.py`     | `empty-frontmatter-value`   | 検査対象frontmatterキーの値が空になっている。                                                 |
| `SRC005`  | `check_sources.py`     | `unexpanded-placeholder`    | `{{...}}` 形式のテンプレート値が残っている。                                                  |
| `SRC006`  | `check_sources.py`     | `invalid-filename`          | ファイル名が `YYYY-MM-DD_slug.md` 形式ではない。                                              |
| `SRC007`  | `check_sources.py`     | `created-mismatch`          | ファイル名の日付とfrontmatterの `created` が一致していない。                                  |
| `IMG001`  | `check_image_links.py` | `missing-image`             | ローカル画像リンクの参照先ファイルが存在しない。                                              |
| `IMG002`  | `check_image_links.py` | `noncanonical-image-target` | ローカル画像リンクがURLエンコードされている、またはスペースを含んでいる。                     |
| `WIKI001` | `check_wiki_links.py`  | `unindexed-page`            | Wikiページが `wiki/index.md` からリンクされていない。                                         |
| `WIKI002` | `check_wiki_links.py`  | `missing-link-target`       | ローカルリンクの参照先ファイルが存在しない。                                                  |
| `WIKI003` | `check_wiki_links.py`  | `emphasized-link-label`     | リンクテキストにファイル名のアンダースコアが残り、強調として解釈されている。                  |
| `WIKI004` | `check_wiki_links.py`  | `unreferenced-source`       | `sources/` のメモがどのWikiページからも参照されていない (`--check-unreferenced` 指定時のみ)。 |
| `HTML001` | `check_html.py`        | `external-resource`         | テンプレートの任意ブロック以外でリソースを外部URLから読み込んでいる (`a` のリンクは対象外)。  |
| `HTML002` | `check_html.py`        | `disallowed-script`         | テンプレート外のscriptを使っている、または実行ブロックを変更している。                        |
| `HTML003` | `check_html.py`        | `iframe-forbidden`          | iframeタグを使用している。                                                                    |
| `HTML004` | `check_html.py`        | `stylesheet-mismatch`       | CSSがテンプレートと一致しない、またはページ固有のCSSを追加している。                          |
| `HTML005` | `check_html.py`        | `missing-wiki-source`       | 由来meta (`wiki-source`) が無い、または形式が不正 (`html/index.html` は免除)。                |
| `HTML006` | `check_html.py`        | `missing-link-target`       | ローカルリンクまたは由来metaの参照先ファイルが存在しない。                                    |
| `HTML007` | `check_html.py`        | `unexpanded-placeholder`    | `{{...}}` 形式のテンプレート値が残っている。                                                  |
| `HTML008` | `check_html.py`        | `stale-page`                | 由来metaの `updated` が参照先Markdownの現在値と異なる (警告のみ、commitはブロックしない)。    |
| `HTML009` | `check_html.py`        | `invalid-navigation`        | サイドバー、見出しid、単語帳、ページ内リンクが不正。                                          |

## Setup

1. このテンプレートから新規リポジトリを作成する。
2. Node、Python、oxfmt、prek、skills CLIの版は`mise.toml`で固定している。リポジトリ直下でツールとNodeの依存を入れ、スキルを復元してpre-commit hookを導入する。

```sh
mise install
npm install
mise run install-skills
mise exec -- prek install
```

Pythonの仮想環境 `.venv` は、miseを有効にしたshellでリポジトリに入ったときか、初回の `mise exec` でmiseが作る。
リポジトリ内の `python3` は、この仮想環境を通して固定した版を指す。

検証は次のコマンドでも手動実行できる。

```sh
python3 scripts/check_sources.py
python3 scripts/check_image_links.py
python3 scripts/check_wiki_links.py
python3 scripts/check_html.py
```

Markdownのフォーマットにはoxfmtをprekのpre-commit hookで使用する。
oxfmtのhookは `language: system` とし、`mise exec -- oxfmt` で手動実行と同じ版を使う。
oxfmtはリンクテキスト内のアンダースコアを強調記号として解釈するため、原資料へのリンクを書くときはファイル名をそのまま貼らない。
崩れは `check_wiki_links.py` の `WIKI003` で検出できる。

## 検索 Cheet Sheet

| コマンド                           | 用途                                                    |
| ---------------------------------- | ------------------------------------------------------- |
| `rg 'キーワード'`                  | repo全体を検索する                                      |
| `rg -t md 'キーワード'`            | Markdownファイルだけを検索する                          |
| `rg 'キーワード' wiki/ sources/`   | ディレクトリを絞って検索する                            |
| `rg -g '!archive/**' 'キーワード'` | `archive/` を除外して検索する                           |
| `rg -i 'llm wiki'`                 | 大文字小文字を無視して検索する                          |
| `rg -F '[1]'`                      | 正規表現ではなく固定文字列として検索する (引用番号など) |
| `rg -l 'キーワード'`               | ヒットしたファイル名だけを表示する                      |
| `rg -C 2 'キーワード'`             | ヒット行の前後2行も表示する                             |
| `rg -c 'キーワード'`               | ファイルごとのヒット件数を表示する                      |
