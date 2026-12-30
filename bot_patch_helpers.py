# -*- coding: utf-8 -*-
"""
Helper functions to read, update, export, format, and delete session metadata
and phone numbers inside bot_database.db (kv_store).
"""
import io
import json
import zipfile
from typing import Dict, Any, Optional, List, Tuple
from receiver_bridge import kv_get, kv_set, decrypt_session

DEFAULT_DELIVERY_MODE = "session"


def normalize_delivery_mode(raw: Optional[str]) -> str:
    val = str(raw or "").strip().lower()
    if "zip" in val or "زیپ" in val:
        return "zip"
    if "jsonl" in val or "json" in val:
        return "jsonl"
    return "session"


def get_delivery_mode(config: Optional[Dict[str, Any]] = None) -> str:
    cfg = config if isinstance(config, dict) else kv_get("config", {})
    if not isinstance(cfg, dict):
        return DEFAULT_DELIVERY_MODE
    return normalize_delivery_mode(cfg.get("delivery_mode") or cfg.get("delivery_method") or DEFAULT_DELIVERY_MODE)


def build_delivery_artifacts(
    accounts: List[Dict[str, Any]],
    mode: Optional[str] = None,
    prefix: str = "accounts",
) -> List[Tuple[str, bytes, str]]:
    """
    Returns a list of (filename, content_bytes, caption) for admin delivery.
    Default mode is 'session' (.session files).
    """
    resolved_mode = normalize_delivery_mode(mode or get_delivery_mode())
    if not accounts:
        empty_name = f"{prefix}_empty.txt"
        return [(empty_name, b"", f"هیچ اکانتی برای ارسال ({resolved_mode}) یافت نشد.")]

    if resolved_mode == "session":
        artifacts: List[Tuple[str, bytes, str]] = []
        for idx, acc in enumerate(accounts, start=1):
            phone = str(acc.get("phone") or f"account_{idx}").strip().replace("+", "")
            session_plain = str(acc.get("string_session_plain") or decrypt_session(acc.get("string_session", ""))).strip()
            country = str(acc.get("country") or "UNKNOWN").upper()
            email = str(acc.get("email") or "").strip()
            two_fa = str(acc.get("two_fa") or "").strip()
            filename = f"{phone}.session"
            caption = (
                f"📁 Session: +{phone}\n"
                f"🌍 Country: {country}"
                + (f"\n📧 Email: {email}" if email else "")
                + (f"\n🔐 2FA: {two_fa}" if two_fa else "")
            )
            artifacts.append((filename, session_plain.encode("utf-8"), caption))
        return artifacts

    if resolved_mode == "zip":
        buf = io.BytesIO()
        manifest = []
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            for idx, acc in enumerate(accounts, start=1):
                phone = str(acc.get("phone") or f"account_{idx}").strip()
                clean_phone = phone.replace("+", "")
                session_plain = str(acc.get("string_session_plain") or decrypt_session(acc.get("string_session", ""))).strip()
                country = str(acc.get("country") or "UNKNOWN").upper()
                email = str(acc.get("email") or "").strip()
                two_fa = str(acc.get("two_fa") or "").strip()
                zf.writestr(f"{clean_phone}.session", session_plain.encode("utf-8"))
                manifest.append({
                    "phone": phone,
                    "country": country,
                    "email": email,
                    "two_fa": two_fa,
                })
            zf.writestr("metadata.json", json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8"))
        return [(f"{prefix}_sessions.zip", buf.getvalue(), f"🗜️ Zip ({len(accounts)} اکانت)")]

    # jsonl mode
    lines = []
    for acc in accounts:
        lines.append(json.dumps({
            "phone": acc.get("phone", ""),
            "country": acc.get("country", ""),
            "session": acc.get("string_session_plain") or decrypt_session(acc.get("string_session", "")),
            "email": acc.get("email", ""),
            "two_fa": acc.get("two_fa", ""),
        }, ensure_ascii=False))
    return [(f"{prefix}_accounts.jsonl", "\n".join(lines).encode("utf-8"), f"📄 JSONL ({len(accounts)} اکانت)")]


def get_account_with_session(phone: str) -> Optional[Dict[str, Any]]:
    accounts = kv_get("accounts_pool", {})
    rec = accounts.get(str(phone).strip())
    if not isinstance(rec, dict):
        return None
    out = dict(rec)
    out["string_session_plain"] = decrypt_session(rec.get("string_session", ""))
    return out


def delete_account_and_metadata(phone: str) -> bool:
    phone = str(phone).strip()
    accounts = kv_get("accounts_pool", {})
    if phone not in accounts:
        return False
    rec = accounts.pop(phone)
    kv_set("accounts_pool", accounts)

    country = str(rec.get("country", "UNKNOWN")).upper()
    by_country = kv_get("accounts_by_country", {})
    if country in by_country and isinstance(by_country[country], list):
        by_country[country] = [p for p in by_country[country] if p != phone]
        if not by_country[country]:
            by_country.pop(country, None)
        kv_set("accounts_by_country", by_country)
    return True


def list_accounts_filtered(mode: str = "all") -> List[Dict[str, Any]]:
    accounts = kv_get("accounts_pool", {})
    if not isinstance(accounts, dict):
        return []
    result: List[Dict[str, Any]] = []
    for phone, rec in accounts.items():
        if not isinstance(rec, dict):
            continue
        delivered = bool(rec.get("delivered", False))
        code_received = bool(rec.get("code_received", False))
        if mode == "delivered" and not delivered:
            continue
        if mode == "undelivered" and delivered:
            continue
        if mode == "no_code" and code_received:
            continue
        if mode == "with_code" and not code_received:
            continue
        item = dict(rec)
        item["phone"] = phone
        item["string_session_plain"] = decrypt_session(rec.get("string_session", ""))
        result.append(item)
    return result


def delete_accounts_by_filter(mode: str = "all") -> int:
    accounts = kv_get("accounts_pool", {})
    if not isinstance(accounts, dict) or not accounts:
        return 0
    to_delete: List[str] = []
    for phone, rec in accounts.items():
        if not isinstance(rec, dict):
            continue
        code_received = bool(rec.get("code_received", False))
        if mode == "all":
            to_delete.append(phone)
        elif mode == "with_code" and code_received:
            to_delete.append(phone)
    for phone in to_delete:
        accounts.pop(phone, None)
    kv_set("accounts_pool", accounts)

    by_country = kv_get("accounts_by_country", {})
    if isinstance(by_country, dict):
        new_by_country: Dict[str, List[str]] = {}
        for c, phones in by_country.items():
            if not isinstance(phones, list):
                continue
            kept = [p for p in phones if p in accounts]
            if kept:
                new_by_country[c] = kept
        kv_set("accounts_by_country", new_by_country)
    return len(to_delete)
