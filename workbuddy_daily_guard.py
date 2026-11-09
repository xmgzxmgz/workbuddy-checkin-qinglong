#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
WorkBuddy 签到兜底 + 盲盒自动抽

用途
    每天 08:20 运行（主签到任务 08:00 起有 0~7 分钟随机延迟，此处做二次校验）
    1. 查每个账号的签到状态，未签则补签一次（防「任务根本没跑」的静默漏签）
    2. 查宠物能量与盲盒额度，够一次就自动抽（能量只能用在盲盒上，攒着没用）

数据源
    WB_TOKEN_JSON 指向的 token.json 里的 workbuddy.accounts
    （未设置时回退到 /ql/data/scripts/ZaiZaiCat-Checkin/config/token.json）

推送
    只在「发生补签 / 抽到盲盒 / 账号异常」时推 Bark，平时静默，避免每天多一条噪音

退出码
    全部账号异常 -> 1，其余 -> 0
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
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36")

MAX_OPEN = 5          # 单次最多抽几个盲盒，防止一次把能量抽空看不出明细


def log(msg=""):
    print(msg, flush=True)


def call(method, path, token, uid, body=None, timeout=25):
    data = None if method == "GET" else json.dumps(body or {}).encode()
    req = urllib.request.Request(BASE + path, data=data, method=method)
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


def unwrap(d):
    """兼容 {code,msg,data} 与直接返回 data 两种结构"""
    if isinstance(d, dict) and isinstance(d.get("data"), dict):
        return d["data"]
    return d if isinstance(d, dict) else {}


def num(obj, *keys):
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


def pick(obj, *keys):
    for k in keys:
        if obj.get(k) is not None:
            return obj[k]
    return None


def checkin_status(acc):
    """返回 (status_dict, err)"""
    for path in ("/billing/meter/checkin-activity-status", "/billing/meter/checkin-status"):
        st, d = call("POST", path, acc.get("access_token") or "", acc.get("uid") or "")
        if st == 200 and (d.get("data") is not None or d.get("today_checked_in") is not None):
            return unwrap(d), None
    return {}, "签到状态查询失败 HTTP %s" % st


def do_checkin(acc):
    st, d = call("POST", "/billing/meter/daily-checkin", acc.get("access_token") or "",
                 acc.get("uid") or "")
    data = unwrap(d)
    msg = str(d.get("msg") or "")
    if d.get("code") == 10001 or "已签到" in msg:
        return 0, "ALREADY"
    if st == 200 and (d.get("code") in (0, None) or data):
        return num(data, "credit", "today_credit", "todayCredit"), None
    return 0, "HTTP %s %s" % (st, msg[:40] or str(d.get("err") or "")[:40])


def pet_quantities(acc):
    """返回 (balance, cost, affordable, max_open, err)"""
    st1, d1 = call("GET", "/activity/growth/energy", acc.get("access_token") or "",
                   acc.get("uid") or "")
    st2, d2 = call("GET", "/activity/growth/buddy/quota", acc.get("access_token") or "",
                   acc.get("uid") or "")
    if st1 != 200 or st2 != 200:
        return 0, 0, 0, 0, "成长接口 HTTP %s/%s" % (st1, st2)
    q = unwrap(d2)
    return (num(q, "balance"), num(q, "cost_per_open"),
            int(num(q, "affordable")), int(num(q, "max_open_count")), None)


def open_box(acc, count):
    st, d = call("POST", "/activity/growth/buddy/open", acc.get("access_token") or "",
                 acc.get("uid") or "", {"count": count})
    data = unwrap(d)
    if st == 200 and (d.get("code") in (0, None)):
        return data, None
    return {}, "HTTP %s %s" % (st, str(d.get("msg") or d.get("err") or "")[:40])


def bark(title, content):
    try:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import notify_safe
        notify_safe.send(title, content)
        log("📣 推送已提交")
    except Exception as e:
        log("⚠️ 推送异常: %s" % e)


def main():
    try:
        cfg = json.load(open(CFG, encoding="utf-8"))
    except Exception as e:
        log("❌ 读取 token.json 失败: %s" % e)
        return 1
    accs = ((cfg.get("workbuddy") or {}).get("accounts")) or []
    if not accs:
        log("❌ 未读到任何账号")
        return 1

    log("========== WorkBuddy 守卫 %s ==========" % time.strftime("%Y-%m-%d %H:%M"))

    push_lines, bad, acts = [], 0, 0

    for a in accs:
        name = a.get("account_name") or "未知"
        st, err = checkin_status(a)
        if err:
            bad += 1
            log("  ❌ %-12s %s" % (name, err))
            push_lines.append("%s ❌ 状态查询失败" % name)
            continue

        checked = pick(st, "today_checked_in", "todayCheckedIn")
        streak = int(num(st, "streak_days", "streakDays"))
        total = int(num(st, "total_credits", "totalCredits"))

        if checked:
            log("  ✅ %-12s 今日已签  连签 %d 天  总积分 %d" % (name, streak, total))
        else:
            credit, cerr = do_checkin(a)
            if cerr == "ALREADY":
                log("  ✅ %-12s 状态显示未签，但补签接口回报已签到" % name)
            elif cerr:
                bad += 1
                log("  ❌ %-12s 补签失败: %s" % (name, cerr))
                push_lines.append("%s ⚠️ 补签失败" % name)
                continue
            else:
                acts += 1
                log("  🔧 %-12s 今日未签，已补签 +%.0f 积分" % (name, credit))
                push_lines.append("%s 🔧 补签成功 +%.0f" % (name, credit))

        balance, cost, affordable, max_open, perr = pet_quantities(a)
        if perr:
            log("       └ 宠物: %s" % perr)
            continue
        if affordable < 1:
            log("       └ 能量 %.0f，盲盒每个 %.0f，暂不够开" % (balance, cost))
            continue
        n = min(affordable, max_open or affordable, MAX_OPEN)
        data, oerr = open_box(a, n)
        if oerr:
            log("       └ 开盲盒失败: %s" % oerr)
            continue
        acts += 1
        gained = num(data, "credit", "total_credit", "reward", "totalCredit")
        detail = json.dumps(data, ensure_ascii=False)
        log("       └ 🎁 开 %d 个盲盒 -> %s" % (n, detail[:160]))
        push_lines.append("%s 🎁 抽 %d 个盲盒 %s" % (
            name, n, ("+%.0f 积分" % gained) if gained else ""))

    if acts or bad:
        bark("WorkBuddy 守卫", "\n".join(push_lines or ["无异常"]))
    else:
        log("（无补签、无盲盒，今日不推送）")

    log("========== 完成 ==========")
    return 1 if bad == len(accs) else 0


if __name__ == "__main__":
    sys.exit(main())
