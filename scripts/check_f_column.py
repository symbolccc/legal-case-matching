#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
F 列体检脚本 — 规则库案例匹配 skill

检查项：
  1. 全角括号案号（应改半角）
  2. 当年案号（客户复核走法信，当年案号未收录）
  3. 疑似缺字的案号（如"（2025）浙04行终号"）
  4. 非案号内容（描述文字、无案号说明）
  5. 为空或"0"的行

用法：
  python3 check_f_column.py --url "<飞书URL>" --sheet-id <id>
  python3 check_f_column.py --url "<URL>" --sheet-id <id> --col F --start 1 --end 270
"""

import argparse
import json
import re
import subprocess
import sys
from datetime import date

# 案号模式：括号年份 + 法院代字 + 类型 + 序号
CASE_RE = re.compile(r"^[（(]\d{4}[）)][\u4e00-\u9fa5]{1,6}\d*[\u4e00-\u9fa5]{1,4}\d+号?$")
FULLWIDTH_YEAR_RE = re.compile(r"[（(]\d{4}[）)]")
YEAR_RE = re.compile(r"[（(](\d{4})[）)]")


def read_column(url, sheet_id, col, start, end):
    """用 lark-cli 读取一列，返回 {行号: 内容}"""
    cmd = [
        "lark-cli", "sheets", "+csv-get",
        "--url", url,
        "--sheet-id", sheet_id,
        "--range", f"{col}{start}:{col}{end}",
        "--as", "user",
    ]
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    except subprocess.TimeoutExpired:
        print("读取超时", file=sys.stderr)
        sys.exit(1)

    if out.returncode != 0:
        print(f"lark-cli 报错：{out.stderr[:300]}", file=sys.stderr)
        sys.exit(1)

    try:
        data = json.loads(out.stdout)
    except json.JSONDecodeError:
        print(f"返回不是 JSON：{out.stdout[:300]}", file=sys.stderr)
        sys.exit(1)

    csv_text = data.get("data", {}).get("annotated_csv", "")
    rows = {}
    for line in csv_text.split("\n"):
        if not line.startswith("[row="):
            continue
        r = int(line[5:line.index("]")])
        val = line[line.index("]") + 2:].strip()
        rows[r] = val
    return rows


def check(rows, this_year):
    issues = {
        "fullwidth": [],
        "this_year": [],
        "suspect": [],
        "non_case": [],
        "empty": [],
        "ok": [],
    }

    for r, val in sorted(rows.items()):
        # 表头
        if val in ("检索案例", "关联案例", ""):
            if val == "":
                issues["empty"].append((r, ""))
            continue

        if val == "0":
            issues["empty"].append((r, "0"))
            continue

        # 只检测「年份括号」是否全角，批注里的普通全角括号不算问题
        fw_years = [
            m.group(0)
            for m in FULLWIDTH_YEAR_RE.finditer(val)
            if "（" in m.group(0) or "）" in m.group(0)
        ]
        if fw_years:
            issues["fullwidth"].append((r, f"{val}  ← 待改：{'、'.join(fw_years)}"))

        # 提取所有案号（可能分号分隔多条）
        parts = re.split(r"[；;]", val)
        case_parts = [p.strip() for p in parts if YEAR_RE.search(p)]

        if not case_parts:
            issues["non_case"].append((r, val))
            continue

        for part in case_parts:
            m = YEAR_RE.search(part)
            if m and m.group(1) == str(this_year):
                issues["this_year"].append((r, part))

            # 疑似缺字：有"终""初""申""再"等字样但缺序号
            if re.search(r"(终|初|申|再)[字第]?号$", part.replace(")", "")):
                issues["suspect"].append((r, part))
            elif not CASE_RE.match(part.replace("（", "(").replace("）", ")")):
                # 宽松判断：有年份有号但有明显缺字
                if re.search(r"[行民刑执][\u4e00-\u9fa5]{0,3}号$", part) and not re.search(r"\d+号$", part):
                    issues["suspect"].append((r, part))

        if not any(i[0] == r for k in ("fullwidth", "this_year", "suspect") for i in issues[k]):
            issues["ok"].append((r, val))

    return issues


def report(issues, this_year):
    total = sum(len(v) for v in issues.values())

    print(f"=== F 列体检（当年 {this_year}）===\n")

    if issues["fullwidth"]:
        print(f"[全角括号] {len(issues['fullwidth'])} 处 — 需改半角")
        for r, v in issues["fullwidth"]:
            print(f"  行{r}: {v}")
        print()

    if issues["this_year"]:
        print(f"[当年案号] {len(issues['this_year'])} 处 — 客户走法信查不到，建议换")
        for r, v in issues["this_year"]:
            print(f"  行{r}: {v}")
        print()

    if issues["suspect"]:
        print(f"[疑似缺字] {len(issues['suspect'])} 处 — 需补全或换案例")
        for r, v in issues["suspect"]:
            print(f"  行{r}: {v}")
        print()

    if issues["non_case"]:
        print(f"[非案号内容] {len(issues['non_case'])} 处 — 需确认是描述文字还是漏填")
        for r, v in issues["non_case"]:
            print(f"  行{r}: {v[:60]}{'...' if len(v) > 60 else ''}")
        print()

    if issues["empty"]:
        zero = sum(1 for _, v in issues["empty"] if v == "0")
        blank = len(issues["empty"]) - zero
        print(f"[空或 0] {len(issues['empty'])} 处（'0' {zero} 个，空白 {blank} 个）")
        blank_rows = [r for r, v in issues["empty"] if v == ""]
        if blank_rows:
            # 只显示前 30 个，避免刷屏
            print(f"  空白行: {blank_rows[:30]}{' ...' if len(blank_rows) > 30 else ''}")
        print()

    print(f"通过: {len(issues['ok'])} 行")
    print(f"问题: {total - len(issues['ok']) - len(issues['empty'])} 处（不含空行）")

    blocking = (
        len(issues["fullwidth"]) + len(issues["this_year"]) + len(issues["suspect"])
    )
    print()
    if blocking == 0:
        print("结论：格式与年份检查通过，可以交付。")
    else:
        print(f"结论：{blocking} 处需修正后才能交付。")


def main():
    ap = argparse.ArgumentParser(description="F 列案号体检")
    ap.add_argument("--url", required=True, help="飞书表格 URL")
    ap.add_argument("--sheet-id", required=True, help="sheet id")
    ap.add_argument("--col", default="F", help="列字母，默认 F")
    ap.add_argument("--start", type=int, default=1, help="起始行，默认 1")
    ap.add_argument("--end", type=int, default=300, help="结束行，默认 300")
    ap.add_argument("--year", type=int, default=None, help="当年年份，默认取系统当前年")
    args = ap.parse_args()

    this_year = args.year or date.today().year
    rows = read_column(args.url, args.sheet_id, args.col, args.start, args.end)

    if not rows:
        print("未读到任何数据，检查 URL 和 sheet-id", file=sys.stderr)
        sys.exit(1)

    issues = check(rows, this_year)
    report(issues, this_year)


if __name__ == "__main__":
    main()
