#!/usr/bin/env python3
"""Sync Lanqiao Cup provincial-problem metadata into a Git-friendly archive."""

from __future__ import annotations

import argparse
import csv
import io
import json
import re
import sys
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[1]
API_ENDPOINT = "https://www.lanqiao.cn/api/v2/problems/"
PROBLEM_URL = "https://www.lanqiao.cn/problems/{problem_id}/learning/"
LANQIAO_HOME = "https://www.lanqiao.cn/"
USER_AGENT = "lanqiao-provincial-archive/1.0 (+https://github.com/Avenger-Daphne/lanqiao-provincial-2020-2025)"
YEAR_TAG = re.compile(r"^20\d{2}$")
WEB_TAGS = {"Web 前端"}
AI_TAGS = {
    "数据集划分",
    "模型损失计算",
    "SKlearn",
    "NumPy",
    "ONNX",
    "模型推理",
    "图像数据处理",
    "数据转换",
    "数据分析",
    "Pytorch",
    "模型训练与验证",
    "Pandas",
    "Gensim",
    "OpenCV",
    "Self-Attention",
}


def fetch_json(url: str) -> dict[str, Any]:
    request = Request(url, headers={"Accept": "application/json", "User-Agent": USER_AGENT})
    try:
        with urlopen(request, timeout=45) as response:
            return json.load(response)
    except HTTPError as exc:
        raise RuntimeError(f"Lanqiao API returned HTTP {exc.code}: {url}") from exc
    except URLError as exc:
        raise RuntimeError(f"Could not reach Lanqiao API: {exc.reason}") from exc


def fetch_provincial_problems() -> list[dict[str, Any]]:
    query = urlencode({"tags": "省赛", "page_size": 1000})
    url: str | None = f"{API_ENDPOINT}?{query}"
    problems_by_id: dict[int, dict[str, Any]] = {}
    seen_pages: set[str] = set()
    expected_count: int | None = None

    while url:
        if url in seen_pages:
            raise RuntimeError(f"Lanqiao API pagination loop detected at {url}")
        seen_pages.add(url)

        payload = fetch_json(url)
        if expected_count is None:
            expected_count = int(payload["count"])

        for problem in payload.get("results", []):
            problems_by_id[int(problem["id"])] = problem

        url = payload.get("next")

    if expected_count is None:
        raise RuntimeError("Lanqiao API returned no count")
    if len(problems_by_id) != expected_count:
        raise RuntimeError(
            f"Expected {expected_count} unique provincial problems, got {len(problems_by_id)}"
        )

    return [problems_by_id[key] for key in sorted(problems_by_id)]


def year_from_tags(tags: list[str]) -> int | None:
    years = [int(tag) for tag in tags if YEAR_TAG.fullmatch(tag)]
    if len(years) > 1:
        raise RuntimeError(f"Problem has multiple year tags: {tags}")
    return years[0] if years else None


def difficulty_label(level: int) -> str:
    if level <= 0:
        return "未标注"
    if level <= 2:
        return "入门"
    if level <= 4:
        return "基础"
    if level <= 6:
        return "进阶"
    if level <= 8:
        return "提高"
    return "挑战"


def track_from_tags(tags: list[str]) -> str:
    tag_set = set(tags)
    if tag_set & WEB_TAGS:
        return "Web 应用开发"
    if tag_set & AI_TAGS:
        return "人工智能应用"
    return "算法"


def normalize(
    raw: dict[str, Any], start_year: int, end_year: int
) -> dict[str, Any] | None:
    tags = [str(tag) for tag in raw.get("tags", [])]
    year = year_from_tags(tags)
    if year is None or not start_year <= year <= end_year:
        return None
    if "省赛" not in tags:
        return None

    level = int(raw.get("difficulty_level") or 0)
    statistics = raw.get("statistics") or {}
    pass_rate = statistics.get("pass_rate")
    topic_tags = [tag for tag in tags if tag not in {"蓝桥杯", "省赛"} and not YEAR_TAG.fullmatch(tag)]

    return {
        "official_id": int(raw["id"]),
        "title": str(raw["name"]),
        "year": year,
        "stage": "省赛",
        "track": track_from_tags(topic_tags),
        "difficulty_level": level,
        "difficulty_label": difficulty_label(level),
        "difficulty_value": int(raw.get("difficulty_value") or 0),
        "pass_rate": float(pass_rate) if pass_rate is not None else None,
        "students_count": int(statistics.get("students_count") or 0),
        "tags": topic_tags,
        "source_tags": tags,
        "official_url": PROBLEM_URL.format(problem_id=raw["id"]),
    }


def markdown_cell(value: object) -> str:
    return str(value).replace("|", "\\|").replace("\n", " ")


def percent(value: float | None) -> str:
    return "—" if value is None else f"{value * 100:.1f}%"


def sorted_for_display(problems: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(problems, key=lambda item: (item["difficulty_level"], item["official_id"]))


def render_year_page(year: int, problems: list[dict[str, Any]]) -> str:
    difficulty_counts = Counter(problem["difficulty_label"] for problem in problems)
    track_counts = Counter(problem["track"] for problem in problems)
    difficulty_text = "、".join(
        f"{label} {difficulty_counts[label]}"
        for label in ("入门", "基础", "进阶", "提高", "挑战", "未标注")
        if difficulty_counts[label]
    )
    track_text = "、".join(
        f"{track} {track_counts[track]}"
        for track in ("算法", "Web 应用开发", "人工智能应用")
        if track_counts[track]
    )
    rows = [
        "| 官方题号 | 题目 | 赛道 | 难度 | 通过率 | 练习人次 | 算法/知识点 | 官方入口 |",
        "|---:|---|---|---:|---:|---:|---|---|",
    ]
    for problem in sorted_for_display(problems):
        topic = "、".join(problem["tags"]) or "—"
        title = markdown_cell(problem["title"])
        rows.append(
            f"| {problem['official_id']} | {title} | "
            f"{problem['track']} | "
            f"{problem['difficulty_label']} ({problem['difficulty_level']}) | "
            f"{percent(problem['pass_rate'])} | {problem['students_count']:,} | "
            f"{markdown_cell(topic)} | [练习]({problem['official_url']}) |"
        )

    return "\n".join(
        [
            f"# {year} 年蓝桥杯省赛题目",
            "",
            "> 本页由 `scripts/sync_lanqiao.py` 根据蓝桥杯题库公开元数据生成。"
            "“难度”和“练习人次”为同步时的平台数据，后续可能变化。",
            "",
            f"共收录 **{len(problems)}** 道题：{track_text}。",
            "",
            f"难度分布：{difficulty_text}。",
            "",
            *rows,
            "",
            "[返回总览](../README.md) · [返回主题索引](by-topic.md)",
            "",
        ]
    )


def render_topic_page(problems: list[dict[str, Any]]) -> str:
    tagged: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for problem in problems:
        for tag in problem["tags"]:
            tagged[tag].append(problem)

    lines = [
        "# 算法与知识点索引",
        "",
        "> 一个题目可能出现在多个主题下。标签来自蓝桥杯题库公开元数据。",
        "",
        f"共提取 **{len(tagged)}** 个主题标签。",
        "",
    ]
    for tag, entries in sorted(tagged.items(), key=lambda item: (-len(item[1]), item[0])):
        lines.extend([f"## {tag} ({len(entries)})", ""])
        ordered = sorted(entries, key=lambda item: (item["year"], item["official_id"]))
        for problem in ordered:
            lines.append(
                f"- [{problem['year']} / {problem['official_id']} / "
                f"{markdown_cell(problem['title'])}]({problem['official_url']})"
            )
        lines.append("")
    lines.append("[返回总览](../README.md)")
    lines.append("")
    return "\n".join(lines)


def render_csv(problems: list[dict[str, Any]]) -> str:
    stream = io.StringIO(newline="")
    writer = csv.writer(stream, lineterminator="\n")
    writer.writerow(
        [
            "year",
            "official_id",
            "title",
            "track",
            "difficulty_label",
            "difficulty_level",
            "difficulty_value",
            "pass_rate",
            "students_count",
            "tags",
            "official_url",
        ]
    )
    for problem in sorted_for_display(problems):
        writer.writerow(
            [
                problem["year"],
                problem["official_id"],
                problem["title"],
                problem["track"],
                problem["difficulty_label"],
                problem["difficulty_level"],
                problem["difficulty_value"],
                "" if problem["pass_rate"] is None else f"{problem['pass_rate']:.6f}",
                problem["students_count"],
                ";".join(problem["tags"]),
                problem["official_url"],
            ]
        )
    return stream.getvalue()


def render_readme(
    years: list[dict[str, Any]], retrieved_at: str, start_year: int, end_year: int
) -> str:
    total = sum(item["count"] for item in years)
    year_rows = [
        f"| {item['year']} | {item['count']} | {item['tracks'].get('算法', 0)} | "
        f"{item['tracks'].get('Web 应用开发', 0)} | "
        f"{item['tracks'].get('人工智能应用', 0)} | [查看](docs/{item['year']}.md) |"
        for item in years
    ]
    return "\n".join(
        [
            f"# 蓝桥杯大学生省赛题集（{start_year}—{end_year}）",
            "",
            "这是一个面向检索、复习和二次开发的蓝桥杯省赛题目索引，"
            "覆盖官方题库中标注为省赛的算法、Web 应用开发和人工智能应用题目。"
            "仓库保存官方题号、题名、年份、难度、通过率、练习人次、算法标签和官方练习入口，"
            "不转载需要登录或受版权保护的题面正文。",
            "",
            "## 收录范围",
            "",
            f"- 年份：{start_year}—{end_year}",
            "- 赛事阶段：省赛（以蓝桥杯题库公开元数据中的“省赛”标签为准）",
            f"- 题目总数：**{total}**",
            f"- 数据同步时间：{retrieved_at}",
            "- 数据来源：蓝桥杯官方题库公开列表接口",
            "",
            "## 年份导航",
            "",
            "| 年份 | 总数 | 算法 | Web | 人工智能 | 索引 |",
            "|---:|---:|---:|---:|---:|---|",
            *year_rows,
            "",
            "另见：[算法与知识点索引](docs/by-topic.md)。",
            "",
            "## 数据文件",
            "",
            "- [`data/problems.json`](data/problems.json)：完整快照，适合脚本和网站读取。",
            "- [`data/problems.csv`](data/problems.csv)：表格版，可直接用 Excel、Numbers、LibreOffice 打开。",
            "- [`docs/`](docs/)：按年份和算法标签生成的可浏览 Markdown 页面。",
            "- [`scripts/sync_lanqiao.py`](scripts/sync_lanqiao.py)：从官方题库重新同步并生成全部文件。",
            "",
            "## 使用",
            "",
            "```bash",
            "python scripts/sync_lanqiao.py",
            "```",
            "",
            "检查题目清单是否相对官方当前列表发生变化（忽略实时统计值）：",
            "",
            "```bash",
            "python scripts/sync_lanqiao.py --check",
            "```",
            "",
            "题目练习入口需要按蓝桥杯官网要求登录。题目正文和判题数据不随本仓库分发。",
            "",
            "## 说明",
            "",
            "- 官方题号是稳定标识；修改标题或补充标签时请附蓝桥杯官方题目链接。",
            "- 通过率、练习人数和难度值会随时间变化，JSON 中保存的是同步时快照。",
            "- 本项目只整理公开元数据。蓝桥杯名称、题目正文及相关材料权利归原权利人所有，详见 [NOTICE.md](NOTICE.md)。",
            "",
        ]
    )


def build_files(start_year: int, end_year: int) -> dict[Path, str]:
    raw_problems = fetch_provincial_problems()
    normalized = [
        item
        for raw in raw_problems
        if (item := normalize(raw, start_year, end_year)) is not None
    ]
    normalized.sort(key=lambda item: (item["year"], item["official_id"]))

    if not normalized:
        raise RuntimeError("No problems matched the requested year range")
    ids = [item["official_id"] for item in normalized]
    if len(ids) != len(set(ids)):
        raise RuntimeError("Duplicate official problem IDs detected")

    by_year: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for problem in normalized:
        by_year[problem["year"]].append(problem)

    years = [
        {
            "year": year,
            "count": len(by_year[year]),
            "tracks": dict(Counter(problem["track"] for problem in by_year[year])),
        }
        for year in range(start_year, end_year + 1)
        if by_year[year]
    ]
    retrieved_at = datetime.now(timezone(timedelta(hours=8))).isoformat(timespec="seconds")
    document = {
        "schema_version": 1,
        "title": f"蓝桥杯大学生省赛题集（{start_year}—{end_year}）",
        "source": {
            "name": "蓝桥杯官方题库公开列表接口",
            "homepage": LANQIAO_HOME,
            "list_endpoint": API_ENDPOINT,
            "filter": "tags=省赛",
            "retrieved_at": retrieved_at,
        },
        "selection": {
            "stage": "省赛",
            "start_year": start_year,
            "end_year": end_year,
            "problem_count": len(normalized),
        },
        "years": years,
        "problems": normalized,
    }

    files: dict[Path, str] = {
        ROOT / "data" / "problems.json": json.dumps(
            document, ensure_ascii=False, indent=2
        )
        + "\n",
        ROOT / "data" / "problems.csv": render_csv(normalized),
        ROOT / "docs" / "by-topic.md": render_topic_page(normalized),
        ROOT / "README.md": render_readme(years, retrieved_at, start_year, end_year),
    }
    for year, problems in sorted(by_year.items()):
        files[ROOT / "docs" / f"{year}.md"] = render_year_page(year, problems)
    return files


def stable_problem_identity(problem: dict[str, Any]) -> tuple[Any, ...]:
    """Return fields that identify a problem without volatile platform metrics."""
    return (
        problem["official_id"],
        problem["title"],
        problem["year"],
        problem["stage"],
        problem["track"],
        tuple(sorted(problem["tags"])),
        problem["official_url"],
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start-year", type=int, default=2020)
    parser.add_argument("--end-year", type=int, default=2025)
    parser.add_argument(
        "--check",
        action="store_true",
        help="Compare current files with a fresh official snapshot without writing.",
    )
    args = parser.parse_args()
    if args.start_year > args.end_year:
        parser.error("--start-year must not be greater than --end-year")

    try:
        files = build_files(args.start_year, args.end_year)
    except RuntimeError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    if args.check:
        snapshot_path = ROOT / "data" / "problems.json"
        if not snapshot_path.exists():
            print("error: data/problems.json is missing", file=sys.stderr)
            return 1

        actual_document = json.loads(snapshot_path.read_text(encoding="utf-8"))
        expected_document = json.loads(files[ROOT / "data" / "problems.json"])
        actual = {
            problem["official_id"]: stable_problem_identity(problem)
            for problem in actual_document["problems"]
        }
        expected = {
            problem["official_id"]: stable_problem_identity(problem)
            for problem in expected_document["problems"]
        }
        added = sorted(expected.keys() - actual.keys())
        removed = sorted(actual.keys() - expected.keys())
        changed = sorted(
            problem_id
            for problem_id in expected.keys() & actual.keys()
            if expected[problem_id] != actual[problem_id]
        )
        if added or removed or changed:
            print("Official problem identity drift detected:", file=sys.stderr)
            if added:
                print(f"- added IDs: {', '.join(map(str, added))}", file=sys.stderr)
            if removed:
                print(f"- removed IDs: {', '.join(map(str, removed))}", file=sys.stderr)
            if changed:
                print(f"- changed IDs: {', '.join(map(str, changed))}", file=sys.stderr)
            return 1
        print(f"OK: {len(actual)} problem identities match the official snapshot.")
        return 0

    for path, content in files.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8", newline="\n")
    total = json.loads(files[ROOT / "data" / "problems.json"])["selection"][
        "problem_count"
    ]
    print(f"Synced {total} problems across {args.start_year}-{args.end_year}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
