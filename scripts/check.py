"""Compare anonymized ticket snapshots locally. No network calls or file writes."""

import argparse
import csv
import re
import sys
from datetime import datetime, timezone
from pathlib import Path


FIELDS = "行程,来源,采集时间,出发时间,出发地,目的地,人数,已付款,已出票,已取消".split(",")
SOURCES = ("计划", "回执", "订单")
TRIP = FIELDS[3:7]
STATUS = FIELDS[7:]


def instant(value):
    pattern = (
        r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-5][0-9](?::[0-5][0-9])?"
        r"[+-](?:[01][0-9]|2[0-3]):[0-5][0-9]"
    )
    if re.fullmatch(pattern, value):
        try:
            return datetime.fromisoformat(value).astimezone(timezone.utc)
        except (ValueError, OverflowError):
            pass
    raise ValueError("时间需包含日期和时区偏移，如 2035-04-10T10:00+08:00")


def load(stream):
    reader = csv.reader(stream, strict=True)
    if next(reader, None) != FIELDS:
        raise ValueError("请保留示例的表头和列顺序")
    groups = {}
    for cells in reader:
        if not cells:
            continue
        line = reader.line_num
        try:
            if len(cells) != len(FIELDS):
                raise ValueError("列数与表头不符")
            row = dict(zip(FIELDS, (v.strip() for v in cells)))
            if not re.fullmatch("[A-Z][0-9]{0,2}", row["行程"]):
                raise ValueError("行程请用匿名代号，如 A 或 B12")
            if row["来源"] not in SOURCES:
                raise ValueError("来源限计划、回执、订单")
            for key in ("出发地", "目的地"):
                if not re.fullmatch(r"[\w ()（）-]{0,24}", row[key]):
                    raise ValueError("地点请用简单代号")
            if row["人数"] and not re.fullmatch("[1-9][0-9]*", row["人数"]):
                raise ValueError("人数须为正整数或留空")
            for key in STATUS:
                if row[key] not in ("", "是", "否", "未知"):
                    raise ValueError(f"{key}限是、否、未知或留空")
                if row["来源"] == "计划" and row[key]:
                    raise ValueError("计划行的付款、出票、取消三列须留空")
            row["采集"] = instant(row["采集时间"])
            if row["出发时间"]:
                instant(row["出发时间"])
            row["行号"] = line
            groups.setdefault(row["行程"], []).append(row)
        except ValueError as exc:
            raise ValueError(f"第 {line} 行，{exc}") from None
    if not groups:
        raise ValueError("没有行程记录")
    return groups


def compare(rows, as_of, hours):
    active, notes = {}, []
    for source in SOURCES:
        records = [r for r in rows if r["来源"] == source and r["采集"] <= as_of]
        if not records:
            if source != "回执":
                notes.append(f"缺证 · 没有可用的{source}记录")
            continue
        newest = max(r["采集"] for r in records)
        tied = [r for r in records if r["采集"] == newest]
        if len(tied) > 1:
            lines = "、".join(str(r["行号"]) for r in tied)
            notes.append(f"待核 · {source}同一时刻有多条记录（第 {lines} 行），暂不采用")
            continue
        active[source] = tied[0]
        if source == "订单" and (as_of - newest).total_seconds() > hours * 3600:
            notes.append(f"待核 · 订单快照距核对时点超过 {hours} 小时")

    for key in TRIP + STATUS:
        values = {s: r[key] for s, r in active.items() if r[key] not in ("", "未知")}
        distinct = {instant(v) if key == "出发时间" else v for v in values.values()}
        if len(distinct) > 1:
            detail = "，".join(f"{s} {v}" for s, v in values.items())
            notes.append(f"冲突 · {key}（{detail}）")

    for source in ("计划", "订单"):
        if source in active:
            keys = TRIP if source == "计划" else TRIP + STATUS
            missing = [k for k in keys if active[source][k] in ("", "未知")]
            if missing:
                notes.append(f"缺证 · {source}缺少明确信息（{'、'.join(missing)}）")
    order = active.get("订单", {})
    for key, value in (("已取消", "是"), ("已出票", "否"), ("已付款", "否")):
        if order.get(key) == value:
            notes.append(f"待核 · 订单记录为「{key}＝{value}」")
    return active, notes


def report(groups, as_of, hours):
    print(f"离线比对至 {as_of.isoformat()}（UTC），仅反映表内记录。")
    attention = 0
    for tag, rows in sorted(groups.items()):
        active, notes = compare(rows, as_of, hours)
        attention += bool(notes)
        print(f"\n[{tag}] {'需复核' if notes else '所查字段一致'}")
        for source, row in active.items():
            status = "" if source == "计划" else "  " + "  ".join(
                f"{k}＝{row[k] or '未知'}" for k in STATUS
            )
            print(f"  {source} 第 {row['行号']} 行  {row['采集时间']}{status}")
        future = sum(r["采集"] > as_of for r in rows)
        if future:
            print(f"  已略过晚于核对时点的 {future} 条记录")
        for note in notes:
            print(f"  - {note}")
    print(f"\n共 {len(groups)} 段，{attention} 段需复核。请以最新订单和有效票据为准。")
    return int(attention > 0)


def main():
    parser = argparse.ArgumentParser(description="比对脱敏行程、回执和订单快照")
    parser.add_argument("csv", type=Path, help="UTF-8 CSV 文件")
    parser.add_argument("--as-of", help="核对时点，默认使用当前时间")
    parser.add_argument("--hours", type=int, default=24, help="订单复查间隔，默认 24 小时")
    args = parser.parse_args()
    if args.hours < 1:
        parser.error("复查间隔须为正整数")
    try:
        as_of = instant(args.as_of) if args.as_of is not None else datetime.now(timezone.utc)
        with args.csv.open(encoding="utf-8-sig", newline="") as stream:
            groups = load(stream)
    except (OSError, UnicodeError, csv.Error):
        parser.error("无法读取输入，请检查文件路径、UTF-8 编码和 CSV 引号")
    except ValueError as exc:
        parser.error(str(exc))
    return report(groups, as_of, args.hours)


if __name__ == "__main__":
    sys.exit(main())
