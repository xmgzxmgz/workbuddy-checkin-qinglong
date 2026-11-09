#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
WorkBuddy 额度每日快照

用途
    每天 22:20 拉取各账号额度，落一条历史到 JSONL，并与前一日的快照对比，
    算出「日消耗」和「预计可用天数」，通过 Bark 直推。

数据源
    账号: WB_TOKEN_JSON 指向的 token.json 里的 workbuddy.accounts
          （未设置时回退到 /ql/data/scripts/ZaiZaiCat-Checkin/config/token.json）
    额度: POST /billing/meter/get-user-resource-free-packages
          （paid / summary 两个接口目前返回空包，只有 free 有数据）

历史
    /ql/data/scripts/data/workbuddy_quota_history.jsonl，每天一条，重复运行会覆盖当天

退出码
    全部账号失败 -> 1，其余 -> 0
"""
import json
import os
import sys
import time
import urllib.error
import urllib.request

CFG = (os.environ.get("WB_TOKEN_JSON")
       or "/ql/data/scripts/ZaiZaiCat-Checkin/config/token.json")
BASE = "https://copilot.tencent.com"
DATA_DIR = "/ql/data/scripts/data"
HISTORY = os.path.join(DATA_DIR, "workbuddy_quota_history.jsonl")

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36")

FREE_CODES = [
    "TCACA_code_001_PqouKr6QWV", "TCACA_code_008_cfWoLwvjU4", "TCACA_code_035_ArVxJcGDsm",
    "TCACA_code_006_DbXS0lrypC", "TCACA_code_039_KRcQj7wUat", "TCACA_code_040_mi9rCYg46x",
    "TCACA_code_007_nzdH5h4Nl0", "TCACA_code_028_NtpWi0jzXs", "TCACA_code_029_6wCGEWquYy",
    "TCACA_code_030_BjSt89qTvr", "TCACA_code_037_WxOD3MpI2o",
]


def log(msg=""):
    print(msg, flush=True)


def call(path, token, uid, body="{}", timeout=25):
    req = urllib.request.Request(BASE + path, data=body.encode(), method="POST")
    for k, v in (("Content-Type", "application/json"), ("Accept", "application/json"),
                 ("Authorization", "Bearer " + token), ("X-User-Id", uid), ("User-Agent", UA)):
        req.add_header(k, v)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode("utf-8", "replace") or "{}")
        except Exception:
            return e.code, {}
    except Exception as e:
        return 0, {"err": str(e)}


def num(obj, keys):
    for k in keys:
        v = obj.get(k)
        if isinstance(v, (int, float)):
            return float(v)
        if isinstance(v, str):
            try:
                return float(v)
            except Exception:
                pass
    return 0.0


def load_accounts():
    try:
        cfg = json.load(open(CFG, encoding="utf-8"))
    except Exception as e:
        log("❌ 读取 token.json 失败: %s" % e)
        return []
    return ((cfg.get("workbuddy") or {}).get("accounts")) or []


def fetch_quota(acc):
    """返回 (remain, size, used, err)"""
    day = time.strftime("%Y-%m-%d")
    body = {
        "PageNumber": 1, "PageSize": 100, "Status": [0, 3],
        "SlicePeriodStartTime": day + " 00:00:00",
        "SlicePeriodEndTime": day + " 23:59:59",
        "IsDisplayTotalInfo": True,
        "PackageCodes": FREE_CODES,
    }
    st, d = call("/billing/meter/get-user-resource-free-packages",
                 acc.get("access_token") or "", acc.get("uid") or "", json.dumps(body))
    if st != 200:
        return 0.0, 0.0, 0.0, "HTTP %s %s" % (st, str(d.get("msg") or d.get("err") or "")[:60])
    data = d.get("data") or {}
    pkgs = data.get("Packages") or ((data.get("Response") or {}).get("Data", {}).get("Accounts")) \
        or data.get("Accounts") or []
    if not pkgs:
        return 0.0, 0.0, 0.0, "无额度包返回"
    remain = sum(num(p, ["CapacityRemainPrecise", "CapacityRemain", "Remain",
                         "SlicePeriodCapacityRemain"]) for p in pkgs)
    size = sum(num(p, ["CapacitySizePrecise", "CapacitySize", "Size"]) for p in pkgs)
    used = sum(num(p, ["CapacityUsedPrecise", "CapacityUsed", "Used"]) for p in pkgs)
    return remain, size, used, None


def read_history():
    rows = []
    if not os.path.exists(HISTORY):
        return rows
    try:
        with open(HISTORY, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    rows.append(json.loads(line))
                except Exception:
                    pass
    except Exception as e:
        log("⚠️ 历史文件读取失败（不影响本次）: %s" % e)
    return rows


def write_history(rows):
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        tmp = HISTORY + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            for r in rows:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
        os.replace(tmp, HISTORY)
        return True
    except Exception as e:
        log("⚠️ 历史写入失败: %s" % e)
        return False


def bark(title, content):
    try:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import notify_safe
        notify_safe.send(title, content)
        log("📣 推送已提交: %s" % title)
    except Exception as e:
        log("⚠️ 推送异常: %s" % e)


def main():
    today = time.strftime("%Y-%m-%d")
    accs = load_accounts()
    if not accs:
        log("❌ 未读到任何账号，退出")
        return 1

    log("========== WorkBuddy 额度快照 %s ==========" % today)

    hist = read_history()
    prev = {}
    for r in hist:
        if r.get("date") != today:
            prev = r          # 取最近一个非今天的日期作为基线
    prev_map = {a.get("name"): a for a in (prev.get("accounts") or [])}

    records, fails, lines = [], 0, []
    total_remain = total_size = total_used = 0.0
    total_delta = 0.0
    has_baseline = bool(prev_map)

    for a in accs:
        name = a.get("account_name") or "未知"
        remain, size, used, err = fetch_quota(a)
        if err:
            fails += 1
            log("  ❌ %-12s %s" % (name, err))
            lines.append("%s ❌ %s" % (name, err[:20]))
            continue
        pct = (used / size * 100) if size else 0.0
        old = prev_map.get(name)
        delta = None
        if old and isinstance(old.get("remain"), (int, float)):
            delta = old["remain"] - remain
            total_delta += delta
        total_remain += remain
        total_size += size
        total_used += used

        days = ""
        if delta is not None and delta > 0:
            d_left = remain / delta
            days = "≈%d天" % d_left if d_left < 999 else "充足"
        elif delta is not None:
            days = "未消耗"

        log("  ✅ %-12s 剩余 %6.0f / %6.0f  已用 %3.0f%%  %s" % (
            name, remain, size, pct,
            ("日耗 %.0f  %s" % (delta, days)) if delta is not None else "首次记录"))

        records.append({"name": name, "remain": remain, "size": size,
                        "used": used, "delta": delta})
        lines.append("%-12s %5.0f/%-5.0f %3.0f%%%s" % (
            name, remain, size, pct,
            ("  ↓%.0f/日 %s" % (delta, days)) if delta is not None else "  首次记录"))

    if records:
        log("-" * 52)
        log("合计 剩余 %.0f / %.0f  可用率 %.0f%%%s" % (
            total_remain, total_size,
            (total_remain / total_size * 100) if total_size else 0,
            ("  今日共消耗 %.0f" % total_delta) if has_baseline else ""))

        hist = [r for r in hist if r.get("date") != today]
        hist.append({"date": today, "ts": int(time.time()),
                     "total_remain": total_remain, "total_size": total_size,
                     "accounts": records})
        write_history(hist[-400:])

        head = "总计 %.0f（可用率 %.0f%%）" % (
            total_remain, (total_remain / total_size * 100) if total_size else 0)
        if has_baseline and total_delta > 0:
            head += "  日耗 %.0f" % total_delta
        body = "\n".join(lines)
        if not has_baseline:
            body += "\n（首次记录，明日开始显示日耗）"
        bark("WorkBuddy 额度 " + head, body)

    if fails and fails == len(accs):
        log("❌ 全部账号拉取失败")
        return 1
    log("========== 完成 ==========")
    return 0


if __name__ == "__main__":
    sys.exit(main())
