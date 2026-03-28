#!/usr/bin/env python3
"""YouTube動画検索・関連度評価・要約レポート生成ツール

対話的に検索意図を深堀りし、Claudeが最適な検索クエリを自動生成。
YouTube動画を検索・スコアリング・要約してMarkdownレポートを出力する。

Claude Code (claude -p) を使用するため、Maxプランの使用量から消費されます。
"""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime

import requests
from dotenv import load_dotenv
from youtube_transcript_api import YouTubeTranscriptApi

load_dotenv()

YOUTUBE_API_KEY = os.getenv("YOUTUBE_API_KEY")

# ANTHROPIC_API_KEY が環境にあると claude CLI がAPIキーモードで動いてしまうので除去
os.environ.pop("ANTHROPIC_API_KEY", None)

# claude コマンドのフルパスを起動時に確定（venvがPATHを書き換えても動くように）
CLAUDE_CMD = shutil.which("claude")


# ---------------------------------------------------------------------------
# Claude Code 呼び出し
# ---------------------------------------------------------------------------

def ask_claude(prompt: str) -> str:
    """Claude Code (claude -p) 経由でプロンプトを送信し、応答テキストを返す。"""
    result = subprocess.run(
        [CLAUDE_CMD, "-p", prompt, "--verbose", "--output-format", "json"],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=300,
    )
    if result.returncode != 0 and not result.stdout:
        raise RuntimeError(
            f"claude -p failed (exit {result.returncode}): {result.stderr}"
        )

    items = []
    try:
        data = json.loads(result.stdout)
        items = data if isinstance(data, list) else [data]
    except json.JSONDecodeError:
        for line in result.stdout.strip().splitlines():
            try:
                items.append(json.loads(line))
            except json.JSONDecodeError:
                continue

    text_parts = []
    for obj in items:
        if obj.get("type") == "assistant":
            for block in obj.get("message", {}).get("content", []):
                if block.get("type") == "text":
                    text_parts.append(block["text"])

    output = "\n".join(text_parts).strip()
    if not output:
        raise RuntimeError(
            f"claude -p returned no text. Raw output: {result.stdout[:300]}"
        )
    return output


def ask_claude_json(prompt: str) -> dict:
    """Claudeにプロンプトを送り、JSON応答をパースして返す。"""
    text = ask_claude(prompt)
    # ```json ... ``` ブロックがあれば中身を抽出
    m = re.search(r"```json\s*(.*?)\s*```", text, re.DOTALL)
    json_str = m.group(1) if m else text
    # JSON部分を探す（オブジェクトまたは配列）
    for pattern in [r"\{.*\}", r"\[.*\]"]:
        m2 = re.search(pattern, json_str, re.DOTALL)
        if m2:
            return json.loads(m2.group(0))
    return json.loads(json_str)


# ---------------------------------------------------------------------------
# 対話的な検索意図深堀り
# ---------------------------------------------------------------------------

def refine_search_intent(initial_topic: str, max_rounds: int = 5) -> tuple[str, list[str]]:
    """対話的に検索意図を深堀りし、明確になったら検索クエリを生成して返す。

    Returns:
        (search_intent, queries): 確定した検索意図と生成された検索クエリのリスト
    """
    conversation_context = f"ユーザーの最初のテーマ: {initial_topic}"

    for round_num in range(max_rounds):
        prompt = f"""あなたはYouTube動画リサーチのアシスタントです。
ユーザーが調べたいテーマについて、最適な検索を行うために検索意図を明確にする必要があります。

## これまでの対話
{conversation_context}

## 指示
以下のJSON形式のみで回答してください。他のテキストは不要です。

検索意図が十分に明確な場合:
{{
  "clear": true,
  "intent": "明確化された検索意図（日本語、1〜3文）",
  "queries": ["検索クエリ1", "検索クエリ2", ...],
  "summary": "ユーザーへの確認メッセージ（日本語）"
}}

まだ深堀りが必要な場合:
{{
  "clear": false,
  "understanding": "現時点でのユーザーの意図の理解（日本語）",
  "questions": ["深堀り質問1", "深堀り質問2", ...]
}}

queriesには日本語と英語の両方のクエリを含め、異なる角度から5〜8個生成してください。
質問は2〜4個に絞ってください。"""

        try:
            result = ask_claude_json(prompt)
        except (json.JSONDecodeError, RuntimeError) as e:
            print(f"  WARNING: 応答のパースに失敗しました。再試行します... ({e})")
            continue

        if result.get("clear"):
            intent = result["intent"]
            queries = result["queries"]
            summary = result.get("summary", "")

            print(f"\n  検索意図: {intent}\n")
            if summary:
                print(f"  {summary}\n")
            print("  生成されたクエリ:")
            for i, q in enumerate(queries, 1):
                print(f"    {i}. {q}")

            print()
            confirm = input("  この方向で検索しますか？ [Y/修正内容を入力]: ").strip()
            if not confirm or confirm.lower() in ("y", "yes", "はい"):
                return intent, queries
            else:
                conversation_context += f"\n\nClaudeの理解: {intent}\n生成クエリ: {', '.join(queries)}\nユーザーの修正: {confirm}"
                continue

        # 深堀り質問
        understanding = result.get("understanding", "")
        questions = result.get("questions", [])

        if understanding:
            print(f"\n  現在の理解: {understanding}\n")

        if not questions:
            print("  WARNING: 質問が生成されませんでした。現在の理解で続行します。")
            conversation_context += f"\n\nClaudeの理解: {understanding}\nユーザー: (質問なし、続行)"
            continue

        print("  深堀り質問:")
        for i, q in enumerate(questions, 1):
            print(f"    {i}. {q}")

        print()
        answer = input("  回答 (「skip」で深堀り終了): ").strip()

        if answer.lower() in ("skip", "スキップ"):
            # 現在の理解で強制的にクエリ生成
            conversation_context += f"\n\nClaudeの理解: {understanding}\nユーザー: 深堀り終了、この理解で検索してほしい"
            # 次のループで clear: true が返ることを期待
            continue

        conversation_context += f"\n\nClaudeの理解: {understanding}\nClaudeの質問: {json.dumps(questions, ensure_ascii=False)}\nユーザーの回答: {answer}"

    # max_roundsに達した場合、最後の理解で強制生成
    print("\n  深堀り上限に達しました。現在の理解で検索クエリを生成します...")
    prompt = f"""以下の対話に基づいて、検索意図と検索クエリを生成してください。

## 対話内容
{conversation_context}

## 指示
以下のJSON形式のみで返してください。

{{
  "intent": "明確化された検索意図（日本語、1〜3文）",
  "queries": ["検索クエリ1", "検索クエリ2", ...]
}}

queriesには日本語と英語の両方を含め、5〜8個生成してください。"""

    result = ask_claude_json(prompt)
    return result["intent"], result["queries"]


# ---------------------------------------------------------------------------
# YouTube検索
# ---------------------------------------------------------------------------

def search_youtube(query: str, max_results: int) -> list[dict]:
    """YouTube Data API v3で動画を検索する。"""
    url = "https://www.googleapis.com/youtube/v3/search"
    params = {
        "part": "snippet",
        "q": query,
        "type": "video",
        "order": "relevance",
        "maxResults": max_results,
        "key": YOUTUBE_API_KEY,
    }

    resp = requests.get(url, params=params, timeout=30)
    resp.raise_for_status()
    data = resp.json()

    if "error" in data:
        raise RuntimeError(f"YouTube API error: {data['error']['message']}")

    videos = []
    for item in data.get("items", []):
        snippet = item["snippet"]
        videos.append(
            {
                "video_id": item["id"]["videoId"],
                "title": snippet["title"],
                "description": snippet["description"],
                "channel": snippet["channelTitle"],
                "published_at": snippet["publishedAt"][:10],
            }
        )
    return videos[:max_results]


def search_youtube_multi(queries: list[str], candidates_per_query: int) -> list[dict]:
    """複数クエリでYouTube検索し、重複を排除して統合する。"""
    seen_ids = set()
    all_videos = []

    for query in queries:
        print(f"  - 「{query}」...", end=" ")
        try:
            videos = search_youtube(query, candidates_per_query)
            new_count = 0
            for v in videos:
                if v["video_id"] not in seen_ids:
                    seen_ids.add(v["video_id"])
                    v["matched_query"] = query
                    all_videos.append(v)
                    new_count += 1
            print(f"{len(videos)}件取得 (新規{new_count}件)")
        except requests.exceptions.HTTPError as e:
            print(f"FAILED: {e}")

    return all_videos


# ---------------------------------------------------------------------------
# スコアリング・文字起こし・要約
# ---------------------------------------------------------------------------

def score_videos(search_intent: str, videos: list[dict]) -> list[dict]:
    """統一検索意図に基づいて全動画を一括スコアリングする。"""
    video_list_text = "\n".join(
        f"- video_id: {v['video_id']}\n"
        f"  タイトル: {v['title']}\n"
        f"  説明文: {v['description']}\n"
        f"  チャンネル: {v['channel']}"
        for v in videos
    )

    prompt = f"""以下の検索意図に対して、各YouTube動画の関連度を1〜10でスコアリングしてください。

## 検索意図
{search_intent}

## 動画リスト
{video_list_text}

## 指示
- 各動画について、検索意図との関連度を1（無関係）〜10（完全一致）で評価してください
- スコアの理由も簡潔に日本語で記載してください
- 必ず以下のJSON配列形式のみで返してください。他のテキストは不要です

[
  {{"video_id": "xxx", "score": 8, "reason": "理由"}},
  ...
]"""

    text = ask_claude(prompt)

    json_match = re.search(r"```json\s*(.*?)\s*```", text, re.DOTALL)
    if json_match:
        json_str = json_match.group(1)
    else:
        json_match = re.search(r"\[.*\]", text, re.DOTALL)
        if json_match:
            json_str = json_match.group(0)
        else:
            print("WARNING: スコアリング結果のパースに失敗しました。全動画をスキップします。")
            print(f"  Claude応答: {text[:200]}")
            return []

    return json.loads(json_str)


def get_transcript(video_id: str) -> str | None:
    """youtube-transcript-apiで文字起こしを取得する（日本語優先、なければ英語）。"""
    ytt = YouTubeTranscriptApi()
    try:
        transcript = ytt.fetch(video_id, languages=["ja", "en"])
        return " ".join(entry.text for entry in transcript)
    except Exception as e:
        print(f"  WARNING: 文字起こし取得エラー ({video_id}): {e}")
        return None


def summarize_video(title: str, transcript: str, search_intent: str) -> str:
    """Claude Codeで動画の文字起こしを200〜300字の日本語で要約する。"""
    max_chars = 30000
    if len(transcript) > max_chars:
        transcript = transcript[:max_chars] + "...(以下省略)"

    prompt = f"""以下はYouTube動画「{title}」の文字起こしテキストです。
以下の検索意図の観点から、200〜300字の日本語で要約してください。
動画が英語であっても、必ず日本語で要約してください。
要点を簡潔にまとめ、検索意図に関連する重要な情報を優先してください。

## 検索意図
{search_intent}

## 文字起こし
{transcript}"""

    return ask_claude(prompt)


def generate_overall_summary(
    search_intent: str, queries: list[str], summaries: list[dict]
) -> str:
    """全動画の要約から総合サマリーを生成する。"""
    summaries_text = "\n\n".join(
        f"### {s['title']}\n{s['summary']}" for s in summaries
    )
    queries_text = "、".join(f"「{q}」" for q in queries)

    prompt = f"""以下は{queries_text}などのクエリで検索したYouTube動画群の個別要約です。

## 検索意図
{search_intent}

## 個別要約
{summaries_text}

## 指示
これらを総合して、300〜500字の日本語で全体サマリーを作成してください。
共通する知見、異なる視点、全体的な傾向をまとめてください。"""

    return ask_claude(prompt)


# ---------------------------------------------------------------------------
# レポート生成
# ---------------------------------------------------------------------------

def build_report(
    queries: list[str],
    search_intent: str,
    scored_videos: list[dict],
    summaries: list[dict],
    skipped: list[dict],
    overall_summary: str,
) -> str:
    """Markdownレポートを組み立てる。"""
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    queries_display = " / ".join(f"「{q}」" for q in queries)
    lines = [
        f"# YouTube検索レポート",
        f"\n**検索クエリ**: {queries_display}  ",
        f"**生成日時**: {now}  ",
        f"**検索候補数**: {len(scored_videos)} 件 | **要約対象**: {len(summaries)} 件\n",
        "---\n",
        "## 検索意図\n",
        search_intent,
        "\n---\n",
        "## 全体サマリー\n",
        overall_summary,
        "\n---\n",
        "## 各動画の要約\n",
    ]

    for s in summaries:
        lines.append(f"### {s['title']}\n")
        lines.append(f"- **URL**: https://www.youtube.com/watch?v={s['video_id']}")
        lines.append(f"- **投稿日**: {s['published_at']}")
        lines.append(f"- **チャンネル**: {s['channel']}")
        lines.append(f"- **関連度スコア**: {s['score']}/10")
        lines.append(f"- **スコア理由**: {s['reason']}")
        if s.get("matched_query"):
            lines.append(f"- **検索クエリ**: {s['matched_query']}")
        lines.append(f"\n{s['summary']}\n")

    if skipped:
        lines.append("---\n")
        lines.append("## スキップした動画\n")
        for sk in skipped:
            reason = sk.get("skip_reason", "不明")
            lines.append(
                f"- **{sk['title']}** (ID: {sk['video_id']}) — {reason}"
            )
        lines.append("")

    return "\n".join(lines)


# ---------------------------------------------------------------------------
# メイン
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(
        description="YouTube動画を検索し、Claude Codeで対話的に意図を深堀り・評価・要約してMarkdownレポートを生成"
    )
    parser.add_argument(
        "topic", nargs="?",
        help="検索テーマ（省略時は対話的に入力）"
    )
    parser.add_argument(
        "--candidates", "-c", type=int, default=10,
        help="クエリあたりの取得候補件数 (デフォルト: 10)"
    )
    parser.add_argument(
        "--threshold", "-t", type=int, default=7,
        help="関連度スコア閾値 (デフォルト: 7)"
    )
    parser.add_argument(
        "--max-rounds", "-r", type=int, default=5,
        help="深堀り最大ラウンド数 (デフォルト: 5)"
    )
    parser.add_argument(
        "--output", "-o", help="出力ファイルパス (省略時は自動生成)"
    )
    args = parser.parse_args()

    # APIキーチェック
    if not YOUTUBE_API_KEY:
        print("ERROR: YOUTUBE_API_KEY が設定されていません。.envファイルを確認してください。")
        sys.exit(1)

    # Claude Code CLIの存在確認
    if not CLAUDE_CMD:
        print("ERROR: claude コマンドが見つかりません。Claude Codeをインストールしてください。")
        sys.exit(1)

    # テーマ入力
    topic = args.topic
    if not topic:
        topic = input("検索テーマを入力してください: ").strip()
    if not topic:
        print("テーマが入力されませんでした。")
        sys.exit(0)

    print(f"\nテーマ: {topic}")

    # 1. 対話的に検索意図を深堀り＋クエリ生成
    print("\n[1/6] 検索意図の深堀り中...")
    try:
        search_intent, queries = refine_search_intent(topic, max_rounds=args.max_rounds)
    except (RuntimeError, KeyError) as e:
        print(f"ERROR: 検索意図の深堀りに失敗: {e}")
        sys.exit(1)

    print(f"\n  確定した検索意図: {search_intent}")
    print(f"  検索クエリ数: {len(queries)}個\n")

    # 2. YouTube検索（自動生成クエリ）
    print(f"[2/6] YouTube検索中 (各{args.candidates}件)...")
    videos = search_youtube_multi(queries, args.candidates)

    if not videos:
        print("検索結果が0件でした。テーマを変更してください。")
        sys.exit(0)
    print(f"  → 合計 {len(videos)}件の動画を取得（重複排除済み）\n")

    # 3. 関連度スコアリング
    print("[3/6] Claude Codeで関連度スコアリング中...")
    try:
        scores = score_videos(search_intent, videos)
    except (RuntimeError, json.JSONDecodeError) as e:
        print(f"ERROR: スコアリング失敗: {e}")
        sys.exit(1)

    score_map = {s["video_id"]: s for s in scores}
    skipped = []
    target_videos = []

    for v in videos:
        vid = v["video_id"]
        if vid in score_map:
            s = score_map[vid]
            v["score"] = s["score"]
            v["reason"] = s.get("reason", "")
            if s["score"] >= args.threshold:
                target_videos.append(v)
            else:
                v["skip_reason"] = f"関連度スコア {s['score']}/10 (閾値: {args.threshold})"
                skipped.append(v)
        else:
            v["skip_reason"] = "スコアリング結果なし"
            skipped.append(v)

    print(f"  → 閾値{args.threshold}以上: {len(target_videos)}件 / スキップ: {len(skipped)}件\n")

    if not target_videos:
        print("閾値以上の動画がありませんでした。閾値を下げて再試行してください。")
        sys.exit(0)

    # 4. 文字起こし取得
    print(f"[4/6] 文字起こし取得中 ({len(target_videos)}件)...")
    summarizable = []
    for v in target_videos:
        print(f"  - {v['title'][:50]}...", end=" ")
        transcript = get_transcript(v["video_id"])
        if transcript:
            v["transcript"] = transcript
            summarizable.append(v)
            print("OK")
        else:
            v["skip_reason"] = "文字起こし未対応"
            skipped.append(v)
            print("SKIP (文字起こし未対応)")

    if not summarizable:
        print("文字起こしを取得できる動画がありませんでした。")
        sys.exit(0)
    print()

    # 5. 各動画を要約
    print(f"[5/6] Claude Codeで各動画を要約中 ({len(summarizable)}件)...")
    summaries = []
    for v in summarizable:
        print(f"  - {v['title'][:50]}...", end=" ")
        try:
            summary = summarize_video(v["title"], v["transcript"], search_intent)
            summaries.append(
                {
                    "video_id": v["video_id"],
                    "title": v["title"],
                    "channel": v["channel"],
                    "published_at": v["published_at"],
                    "score": v["score"],
                    "reason": v["reason"],
                    "matched_query": v.get("matched_query", ""),
                    "summary": summary,
                }
            )
            print("OK")
        except RuntimeError as e:
            print(f"ERROR: {e}")
            v["skip_reason"] = f"要約エラー: {e}"
            skipped.append(v)

    if not summaries:
        print("要約を生成できる動画がありませんでした。")
        sys.exit(0)
    print()

    # 6. 総合レポート生成
    print("[6/6] 総合レポート生成中...")
    try:
        overall_summary = generate_overall_summary(search_intent, queries, summaries)
    except RuntimeError as e:
        print(f"WARNING: 総合サマリー生成に失敗: {e}")
        overall_summary = "(総合サマリーの生成に失敗しました)"

    report = build_report(queries, search_intent, videos, summaries, skipped, overall_summary)

    # 出力
    if args.output:
        output_path = args.output
    else:
        safe_topic = re.sub(r"[^\w\s-]", "", topic).strip().replace(" ", "_")[:30]
        date_str = datetime.now().strftime("%Y%m%d")
        output_path = f"report_{date_str}_{safe_topic}.md"

    with open(output_path, "w", encoding="utf-8") as f:
        f.write(report)

    print(f"\nレポートを出力しました: {output_path}")
    print(f"  要約動画数: {len(summaries)}件")
    print(f"  スキップ数: {len(skipped)}件")


if __name__ == "__main__":
    main()
