"""Opt-in OS credential store. Never fall back to file backends."""
import argparse
import getpass
import os
import sys

NAMES={"WEIXIN_TOKEN","QQ_SECRET","FEISHU_APP_SECRET"} | {
    "LINZE_"+suffix+"KEY" for suffix in ("","FAST_","EXPERT_","LOCAL_","WEB_","OPERATIONS_","READING_","GENERAL_")
}
SERVICE="LinZe"


def backend():
    import keyring
    store=keyring.get_keyring()
    if type(store).__module__ not in (
        "keyring.backends.macOS","keyring.backends.Windows","keyring.backends.SecretService"):
        raise RuntimeError("请选择系统钥匙串、Windows Credential Manager 或 Secret Service")
    return store


def secret(name):
    if name not in NAMES:
        raise ValueError()
    if os.getenv(name)=="@vault":
        value=backend().get_password(SERVICE,name)
        if not value:
            raise ValueError("凭据不存在")
        return value
    return os.getenv(name,"")


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("action",choices=["set","remove"])
    parser.add_argument("name",choices=sorted(NAMES))
    args=parser.parse_args()
    if not sys.stdin.isatty():
        parser.error("仅限交互式终端")
    store=backend()
    if args.action=="remove":
        store.delete_password(SERVICE,args.name)
    else:
        value=getpass.getpass("输入新密钥（不回显）：").strip()
        if not value:
            parser.error("密钥不能为空")
        store.set_password(SERVICE,args.name,value)
    print("已更新系统凭据 · "+args.name)


WARNING="疑似凭据已拦截，未保存原文。若已发往外部渠道，请删除消息并更换密钥。"


def protect(text):
    import re
    if re.search(r"(?i)(?:password|密码|口令|api[_ -]?key|access[_ -]?token|secret)\s*[:：=]\s*\S{4,}|\bbearer\s+\S{8,}|\bsk-[a-zA-Z0-9_-]{12,}|-----BEGIN [A-Z ]*PRIVATE KEY-----",text):
        return WARNING
    return text
