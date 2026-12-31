# -*- coding: utf-8 -*-
"""
Helper functions to read, update, export, format, and delete session metadata
and phone numbers inside bot_database.db (kv_store).
"""
import io
import json
import zipfile
from typing import Dict, Any, Optional, List, Tuple
from receiver_bridge import kv_get, kv_set, decrypt_session, enqueue_phones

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
    out["phone"] = str(phone).strip()
    out["string_session_plain"] = decrypt_session(rec.get("string_session", ""))
    return out


def get_next_undelivered_account() -> Optional[Dict[str, Any]]:
    items = list_accounts_filtered("undelivered")
    return items[0] if items else None


def mark_account_manual_handoff(phone: str, code_note: str = "", delivered: bool = True) -> bool:
    phone = str(phone).strip()
    accounts = kv_get("accounts_pool", {})
    if not isinstance(accounts, dict) or phone not in accounts:
        return False
    rec = accounts[phone]
    if not isinstance(rec, dict):
        return False
    rec["delivered"] = bool(delivered)
    if code_note:
        rec["code_received"] = True
        meta = rec.get("meta") if isinstance(rec.get("meta"), dict) else {}
        meta["manual_code"] = code_note
        rec["meta"] = meta
    accounts[phone] = rec
    kv_set("accounts_pool", accounts)
    return True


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


def get_phone_stats_by_country() -> Dict[str, Dict[str, int]]:
    accounts = kv_get("accounts_pool", {})
    if not isinstance(accounts, dict):
        accounts = {}
    by_country = kv_get("accounts_by_country", {})
    if not isinstance(by_country, dict):
        by_country = {}
    queue = kv_get("pending_phones_queue", [])
    if not isinstance(queue, list):
        queue = []

    stats: Dict[str, Dict[str, int]] = {}

    def _ensure(c: str) -> Dict[str, int]:
        c = str(c or "UNKNOWN").strip().upper() or "UNKNOWN"
        if c not in stats:
            stats[c] = {
                "total": 0,
                "with_code": 0,
                "no_code": 0,
                "delivered": 0,
                "undelivered": 0,
                "queued": 0,
            }
        return stats[c]

    seen_phones = set()
    for phone, rec in accounts.items():
        if not isinstance(rec, dict):
            continue
        c = str(rec.get("country") or "UNKNOWN").strip().upper()
        st = _ensure(c)
        st["total"] += 1
        seen_phones.add(str(phone).strip())
        if bool(rec.get("code_received", False)):
            st["with_code"] += 1
        else:
            st["no_code"] += 1
        if bool(rec.get("delivered", False)):
            st["delivered"] += 1
        else:
            st["undelivered"] += 1

    for c, phones in by_country.items():
        if not isinstance(phones, list):
            continue
        st = _ensure(c)
        for p in phones:
            ps = str(p).strip()
            if ps and ps not in seen_phones:
                st["total"] += 1
                st["no_code"] += 1
                st["undelivered"] += 1
                seen_phones.add(ps)

    for item in queue:
        if isinstance(item, dict):
            c = str(item.get("country") or "UNKNOWN").strip().upper()
            _ensure(c)["queued"] += 1
        else:
            _ensure("UNKNOWN")["queued"] += 1

    return dict(sorted(stats.items(), key=lambda kv: kv[0]))


def export_phones_txt_by_status(status: str) -> Tuple[str, bytes, int]:
    items = list_accounts_filtered(status)
    phones = [str(it.get("phone", "")).strip() for it in items if str(it.get("phone", "")).strip()]

    if status in ("no_code", "undelivered"):
        seen = set(phones)
        queue = kv_get("pending_phones_queue", [])
        if isinstance(queue, list):
            for q in queue:
                p = str(q.get("phone", "") if isinstance(q, dict) else q).strip()
                if p and p not in seen:
                    phones.append(p)
                    seen.add(p)

    content = "\n".join(phones).encode("utf-8")
    return f"phones_{status}.txt", content, len(phones)


def delete_accounts_by_filter(mode: str = "all") -> Tuple[int, int]:
    accounts = kv_get("accounts_pool", {})
    if not isinstance(accounts, dict):
        accounts = {}

    if mode == "all":
        deleted_count = len(accounts)
        kv_set("accounts_pool", {})
        kv_set("accounts_by_country", {})
        kv_set("pending_phones_queue", [])
        return deleted_count, 0

    to_delete: List[str] = []
    to_recycle: List[Tuple[str, str]] = []
    for phone, rec in accounts.items():
        if not isinstance(rec, dict):
            continue
        code_received = bool(rec.get("code_received", False))
        country = str(rec.get("country") or "USA").strip().upper()
        if code_received:
            to_delete.append(phone)
        else:
            to_recycle.append((phone, country))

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

    existing_queue = kv_get("pending_phones_queue", [])
    if not isinstance(existing_queue, list):
        existing_queue = []
    queued_phones = {
        str(q.get("phone", "") if isinstance(q, dict) else q).strip()
        for q in existing_queue
    }
    recycled_by_country: Dict[str, List[str]] = {}
    recycled_count = 0
    for phone, country in to_recycle:
        p = str(phone).strip()
        if p and p not in queued_phones:
            recycled_by_country.setdefault(country, []).append(p)
            queued_phones.add(p)
            recycled_count += 1

    for country, plist in recycled_by_country.items():
        enqueue_phones(plist, country=country)

    return len(to_delete), recycled_count
