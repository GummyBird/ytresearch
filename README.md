# ytresearch

YouTube動画を検索し、Claude Codeで対話的に検索意図を深堀りしてから、関連度評価・文字起こし・要約を行い、Markdownレポートを出力するCLIツール。

## 特徴

- **対話的な検索意図の深堀り** — テーマを入力するとClaudeが質問で意図を掘り下げ、明確になるまで再帰的に対話
- **検索クエリの自動生成** — 確定した検索意図から日本語・英語の最適なクエリを自動生成
- **関連度スコアリング** — 検索結果をClaudeが1〜10で評価し、閾値以下をフィルタリング
- **文字起こし＋要約** — 関連度の高い動画の字幕を取得し、200〜300字の日本語で要約
- **Markdownレポート出力** — 全体サマリー・各動画の要約・スキップ理由を一つのレポートに

## 必要なもの

- Python 3.10以上
- [Claude Code](https://docs.anthropic.com/en/docs/claude-code) (CLIがインストール済みでMaxプランにログイン済みであること)
- [YouTube Data API v3](https://console.cloud.google.com/apis/library/youtube.googleapis.com) のAPIキー

> Claude Code (`claude -p`) 経由で処理するため、Anthropic APIキーは不要です。Maxプランの使用量から消費されます。

## セットアップ

```bash
git clone https://github.com/GummyBird/ytresearch.git
cd ytresearch

python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

cp .env.example .env
# .env を編集して YOUTUBE_API_KEY を設定
```

## 使い方

```bash
# 対話的にテーマを入力
python3 ytresearch.py

# テーマを引数で指定
python3 ytresearch.py "Claude Codeを会社経営に活用したい"

# オプション指定
python3 ytresearch.py "テーマ" -c 10 -t 7 -r 3
```

### オプション

| オプション | デフォルト | 説明 |
|---|---|---|
| `topic` | (対話入力) | 検索テーマ |
| `-c`, `--candidates` | 10 | クエリあたりの取得候補件数 |
| `-t`, `--threshold` | 7 | 関連度スコア閾値 (1-10) |
| `-r`, `--max-rounds` | 5 | 深堀り対話の最大ラウンド数 |
| `-o`, `--output` | 自動生成 | 出力ファイルパス |

### 処理フロー

```
テーマ入力
  ↓
[1/6] 対話で検索意図を深堀り → Claudeが質問 → ユーザーが回答 → 繰り返し
  ↓
[2/6] 確定した意図から自動生成されたクエリでYouTube検索
  ↓
[3/6] 全動画を検索意図に基づいてスコアリング
  ↓
[4/6] 閾値以上の動画の文字起こしを取得
  ↓
[5/6] 各動画を200〜300字の日本語で要約
  ↓
[6/6] 全体サマリー + Markdownレポート出力
```

### 深堀り対話の例

```
検索テーマを入力してください: Claude Codeを経営に使いたい

  深堀り質問:
    1. 会社の規模は？
    2. 具体的にどの業務を効率化したい？
    3. 既にAIツールは使っている？

  回答: スタートアップ、バックオフィス全般、AI初心者

  検索意図: スタートアップのバックオフィス業務をClaude Codeで自動化する実践的な方法・事例

  生成されたクエリ:
    1. Claude Code backoffice automation startup
    2. AI エージェント 業務自動化 スタートアップ
    ...

  この方向で検索しますか？ [Y/修正内容を入力]: Y
```

## 出力例

`report_20260328_テーマ名.md` として出力されます。

```markdown
# YouTube検索レポート

**検索クエリ**: 「クエリ1」 / 「クエリ2」 / ...
**検索意図**: ...

## 全体サマリー
...

## 各動画の要約
### 動画タイトル
- URL / 投稿日 / チャンネル / 関連度スコア
要約テキスト...

## スキップした動画
- 動画タイトル — 理由
```

## ライセンス

MIT
