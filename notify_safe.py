#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""青龙推送兜底：Bark 直推（带超时重试），失败再退回官方 notify。

Bark 地址只从环境变量 BARK_PUSH 读取，脚本内不保存任何推送凭证。
未配置 BARK_PUSH 时自动退回青龙官方 notify.send()。
"""
import os
import sys
import time

import requests

try:
    from urllib.parse import quote  # noqa: F401  (兼容旧版保留)
except ImportError:  # py2
    from urllib import quote  # noqa: F401


def _bark(title, content, timeout=15):
    url = (os.environ.get("BARK_PUSH") or "").strip().rstrip("/")
    if not url:
        return False
    payload = {
        "title": title,
        "body": content,
        "group": (os.environ.get("BARK_GROUP") or "青龙").strip(),
        "isArchive": 1,
    }
    for i in range(2):
        try:
            r = requests.post(url, json=payload, timeout=timeout)
            if r.status_code == 200 and '"code":200' in r.text.replace(" ", ""):
                return True
            print("[bark] http=%s %s" % (r.status_code, r.text[:120]))
        except Exception as e:
            print("[bark] 第%d次失败: %s" % (i + 1, e))
        time.sleep(1)
    return False


def send(title, content, **kwargs):
    if _bark(title, content):
        print("bark 推送成功")
        return True
    try:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import notify as ql_notify
        ql_notify.send(title, content, **kwargs)
        return True
    except Exception as e:
        print("[notify] fallback 失败:", e)
        print(title)
        print(content)
        return False


if __name__ == "__main__":
    send(sys.argv[1] if len(sys.argv) > 1 else "测试",
         sys.argv[2] if len(sys.argv) > 2 else "body")
