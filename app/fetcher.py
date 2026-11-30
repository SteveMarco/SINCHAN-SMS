import threading
import time
import re
import logging
from datetime import datetime

log = logging.getLogger("Fetcher")

_stop_events = {}
_threads = {}
_sessions = {}

BUILTIN_PANELS = {
    "ChoiceSMS":   {"url": "http://51.77.52.79/ints",         "ptype": "ints"},
    "FlynSMS":     {"url": "http://91.232.105.47/ints",       "ptype": "ints"},
    "Gaza":        {"url": "http://144.217.71.192/ints",      "ptype": "ints"},
    "GoatPanel":   {"url": "http://167.114.117.67/ints",      "ptype": "ints"},
    "HADI_SMS":    {"url": "http://2.59.169.96/ints",         "ptype": "ints"},
    "ImsPanel":    {"url": "https://www.imssms.org",          "ptype": "ims"},
    "KmSms":       {"url": "http://54.36.173.235/ints",       "ptype": "ints"},
    "Konekta":     {"url": "https://konektapremium.net",      "ptype": "konekta"},
    "MsiSMS":      {"url": "http://145.239.130.45/ints",      "ptype": "ints"},
    "NumberPanel": {"url": "http://51.89.99.105/NumberPanel", "ptype": "numberpanel"},
    "ProofSMS":    {"url": "http://217.182.195.194/ints",     "ptype": "proofsms"},
    "PurplePanel": {"url": "http://85.195.94.50/sms",         "ptype": "standard"},
    "RoxySMS":     {"url": "http://www.roxysms.net",          "ptype": "roxy"},
    "Seven1Tel":   {"url": "http://94.23.120.156/ints",       "ptype": "ints"},
    "SharkSMS":    {"url": "http://65.109.111.158/ints",      "ptype": "ints"},
    "TrueSMS":     {"url": "https://truesms.net",             "ptype": "standard"},
    "VoiceGate":   {"url": "http://51.89.7.175/sms",          "ptype": "voicegate"},
    "Wolf":        {"url": "http://213.32.24.208/ints",       "ptype": "ints"},
    "GreenSMS":    {"url": "http://139.99.9.4/ints",          "ptype": "ints"},
    "FireSMS":     {"url": "http://54.39.104.241/ints",       "ptype": "ints"},
    "SniperPanel": {"url": "http://135.125.222.224/ints",     "ptype": "ints"},
    "MAIT":        {"url": "http://168.119.13.175/ints",      "ptype": "ints"},
    "TimeSMS":     {"url": "https://www.timesms.org",         "ptype": "timesms"},
}

def _detect_otp(text):
    if not text:
        return None
    text = re.sub(r"<#>\s*", "", str(text))
    m = re.search(r"(\d{3,4}-\d{3,4})(?!\d)", text)
    if m:
        return m.group(1)
    m = re.search(
        r"(?:code|otp|pin|passcode|verif\w*|codigo|كود|رمز|رقم|Password|Confirmation)"
        r"[^\d]*(\d{4,8})", text, re.I)
    if m:
        return m.group(1)
    m = re.search(r":\s*(\d{4,8})\b", text)
    if m:
        return m.group(1)
    for m in re.finditer(r"(?<![/\-\d])(\d{4,6})(?![/\-\d])", text):
        c = m.group(1)
        if re.match(r"^20[0-9]{2}$", c):
            continue
        return c
    return None

# ── CLI fallback: many source panels don't provide a real sender ID for
# every SMS — they just send back an empty value or a placeholder like
# "—" / "N/A" / "***". When that happens we detect the service name
# (Facebook, WhatsApp, etc.) straight from the SMS text and show that in
# the CLI column instead of a blank dash.
_INVALID_CLI = {"", "none", "null", "—", "-", "--", "****", "***", "**",
                "*", "n/a", "na", "$", "unknown"}

_SERVICE_KEYWORDS = [
    ("Facebook",     ["facebook", "fb-", "meta business"]),
    ("WhatsApp",     ["whatsapp"]),
    ("Telegram",     ["telegram"]),
    ("Instagram",    ["instagram"]),
    ("Google",       ["google", "gmail"]),
    ("Microsoft",    ["microsoft", "outlook", "hotmail"]),
    ("Apple",        ["apple id", "icloud"]),
    ("Twitter/X",    ["twitter"]),
    ("TikTok",       ["tiktok"]),
    ("Amazon",       ["amazon"]),
    ("PayPal",       ["paypal"]),
    ("Netflix",      ["netflix"]),
    ("Discord",      ["discord"]),
    ("Snapchat",     ["snapchat"]),
    ("Viber",        ["viber"]),
    ("LinkedIn",     ["linkedin"]),
    ("Uber",         ["uber"]),
    ("Line",         ["line "]),

    # ── Crypto / finance / wallets ──
    ("Binance",      ["binance"]),
    ("Coinbase",     ["coinbase"]),
    ("Kraken",       ["kraken"]),
    ("KuCoin",       ["kucoin"]),
    ("OKX",          ["okx"]),
    ("Bybit",        ["bybit"]),
    ("Huobi",        ["huobi"]),
    ("Crypto.com",   ["crypto.com", "crypto com"]),
    ("Bitget",       ["bitget"]),
    ("Payoneer",     ["payoneer"]),
    ("Skrill",       ["skrill"]),
    ("Wise",         ["transferwise", "wise transfer"]),
    ("Revolut",      ["revolut"]),
    ("Chime",        ["chime"]),
    ("Cash App",     ["cash app", "cashapp"]),
    ("Venmo",        ["venmo"]),
    ("Zelle",        ["zelle"]),
    ("Alipay",       ["alipay"]),
    ("WeChat",       ["wechat"]),
    ("Trust Wallet", ["trust wallet"]),
    ("MetaMask",     ["metamask"]),
    ("Robinhood",    ["robinhood"]),
    ("Stripe",       ["stripe"]),
    ("Payeer",       ["payeer"]),

    # ── Ride-hailing / delivery ──
    ("Grab",         ["grab"]),
    ("Bolt",         ["bolt"]),
    ("Careem",       ["careem"]),
    ("InDrive",      ["indrive", "indriver"]),
    ("Ola",          ["ola"]),
    ("Lyft",         ["lyft"]),
    ("Yandex",       ["yandex"]),
    ("Gojek",        ["gojek"]),
    ("Foodpanda",    ["foodpanda"]),
    ("DoorDash",     ["doordash"]),
    ("Grubhub",      ["grubhub"]),
    ("Postmates",    ["postmates"]),
    ("Deliveroo",    ["deliveroo"]),
    ("Glovo",        ["glovo"]),
    ("Zomato",       ["zomato"]),
    ("Swiggy",       ["swiggy"]),
    ("iFood",        ["ifood"]),
    ("Rappi",        ["rappi"]),

    # ── E-commerce ──
    ("eBay",         ["ebay"]),
    ("AliExpress",   ["aliexpress"]),
    ("Alibaba",      ["alibaba"]),
    ("Shopee",       ["shopee"]),
    ("Lazada",       ["lazada"]),
    ("Walmart",      ["walmart"]),
    ("Mercado Libre",["mercado libre", "mercadolibre"]),
    ("Etsy",         ["etsy"]),
    ("Wish",         ["wish.com", "wish app"]),
    ("Temu",         ["temu"]),
    ("Noon",         ["noon.com"]),
    ("Daraz",        ["daraz"]),

    # ── Social / messaging ──
    ("Pinterest",    ["pinterest"]),
    ("Reddit",       ["reddit"]),
    ("Signal",       ["signal app"]),
    ("KakaoTalk",    ["kakaotalk", "kakao talk"]),
    ("Skype",        ["skype"]),
    ("Zoom",         ["zoom.us", "zoom meeting"]),
    ("Slack",        ["slack"]),
    ("Microsoft Teams", ["microsoft teams"]),

    # ── Gaming ──
    ("Steam",        ["steam"]),
    ("Epic Games",   ["epic games"]),
    ("PUBG",         ["pubg"]),
    ("Free Fire",    ["free fire"]),
    ("Garena",       ["garena"]),
    ("Roblox",       ["roblox"]),
    ("Mobile Legends", ["mobile legends"]),
    ("Clash of Clans", ["clash of clans"]),
    ("Riot Games",   ["riot games", "league of legends"]),
    ("Xbox",         ["xbox"]),
    ("PlayStation",  ["playstation"]),
    ("Nintendo",     ["nintendo"]),
    ("Blizzard",     ["blizzard"]),

    # ── Dating ──
    ("Tinder",       ["tinder"]),
    ("Bumble",       ["bumble"]),
    ("Hinge",        ["hinge"]),

    # ── Tech / cloud ──
    ("Yahoo",        ["yahoo"]),
    ("Adobe",        ["adobe"]),
    ("Dropbox",      ["dropbox"]),
    ("GitHub",       ["github"]),

    # ── Travel ──
    ("Airbnb",       ["airbnb"]),
    ("Booking.com",  ["booking.com"]),
    ("Agoda",        ["agoda"]),
    ("Expedia",      ["expedia"]),
]

def _kw_in_text(kw, t):
    """Match a keyword in text. Plain alphanumeric keywords are matched
    with word boundaries so short brand names (e.g. 'Ola', 'Bolt') don't
    false-match inside unrelated words (e.g. 'cola', 'thunderbolt').
    Keywords containing spaces/dots/etc are matched as plain substrings."""
    if re.fullmatch(r"[a-z0-9]+", kw):
        return re.search(r"\b" + re.escape(kw) + r"\b", t) is not None
    return kw in t

def _detect_service(text):
    """Detect a known service/brand name from the SMS body text."""
    if not text:
        return None
    t = str(text).lower()
    for name, keywords in _SERVICE_KEYWORDS:
        for kw in keywords:
            if _kw_in_text(kw, t):
                return name
    return None

# Common filler words that must never be mistaken for a brand name.
_GENERIC_STOPWORDS = {
    "your", "use", "do", "this", "please", "not", "share", "with",
    "anyone", "is", "the", "for", "you", "code", "otp", "verification",
    "verify", "account", "confirm", "confirmation", "password", "pin",
    "valid", "expires", "minutes", "min", "never", "will", "call",
    "number", "one", "time", "login", "signing", "sign", "new",
}

def _guess_brand(text):
    """Last-resort guess for a brand/app name in messages from apps we
    don't have in _SERVICE_KEYWORDS yet — looks for a capitalized word
    sitting right next to 'code'/'OTP'/'verification' or before a colon,
    which is how most OTP SMS name the sending app."""
    if not text:
        return None
    t = str(text)
    patterns = [
        r"\b([A-Z][A-Za-z0-9]{2,20})\s+(?:code|verification|OTP|confirmation|account|password|pin)\b",
        r"\b(?:code|OTP|verification code)\s+for\s+([A-Z][A-Za-z0-9]{2,20})\b",
        r"^\s*([A-Z][A-Za-z0-9]{2,20})\s*[:\-]",
    ]
    for p in patterns:
        for m in re.finditer(p, t):
            candidate = m.group(1)
            if candidate.lower() not in _GENERIC_STOPWORDS:
                return candidate
    return None

def _clean_cli(sender, message):
    """Return a usable CLI value: the real sender if present, otherwise
    the detected/guessed service name, otherwise a dash as last resort."""
    clean = str(sender or "").strip()
    if clean.lower() in _INVALID_CLI:
        clean = ""
    if not clean:
        clean = _detect_service(message) or _guess_brand(message) or "—"
    return clean

def _save_otp(app, provider_id, number, otp, sender, message):
    sender = _clean_cli(sender, message)
    with app.app_context():
        from app.models.provider import OTPLog
        from app.models.sms import SMSNumber, SMSCDR
        from app import db

        num_clean = re.sub(r"\D", "", str(number))
        entry_time = datetime.utcnow()

        # ── Duplicate check: same number + same OTP + same message text ──
        # No time window — if this exact SMS was ever logged before for
        # this number, skip it (this is what stops a panel that re-sends
        # today's full history on every poll from spamming the same entry
        # over and over). Any message with different text — even if it
        # happens to share the same OTP code as an earlier one on the same
        # number — is treated as a new, distinct SMS and saved.
        if otp:
            existing = OTPLog.query.filter_by(
                number=num_clean,
                otp=otp,
                message=message
            ).first()
        else:
            existing = OTPLog.query.filter_by(
                number=num_clean,
                otp="",
                message=message
            ).first()

        if existing:
            log.info(f"Duplicate OTP skipped: {num_clean} → {otp!r}")
            return

        sms_number = SMSNumber.query.filter(
            SMSNumber.number.like(f"%{num_clean[-10:]}")
        ).first()

        matched_range_id = sms_number.range_id if sms_number else None
        if not matched_range_id:
            # No SMSNumber record exists for this number yet — fall back to
            # matching the number's own prefix against known SMD Ranges so
            # the Test Panel / CDR still show the correct range instead of N/A.
            from app.models.sms import SMDRange
            candidate = SMDRange.query.filter(
                SMDRange.is_active.is_(True),
                db.func.length(SMDRange.prefix) > 0
            ).all()
            best_match = None
            for rng in candidate:
                prefix_clean = re.sub(r"\D", "", str(rng.prefix or ""))
                if prefix_clean and num_clean.startswith(prefix_clean):
                    if not best_match or len(prefix_clean) > len(re.sub(r"\D", "", str(best_match.prefix or ""))):
                        best_match = rng
            if best_match:
                matched_range_id = best_match.id

        user_id = None
        if sms_number:
            user_id = sms_number.client_id or sms_number.agent_id

        entry = OTPLog(
            provider_id=provider_id,
            number=num_clean,
            otp=otp,
            sender=sender,
            message=message,
            received_at=entry_time,
            number_id=sms_number.id if sms_number else None,
            user_id=user_id
        )
        db.session.add(entry)

        # ── Also write into SMSCDR so Agent CDR Reports + SMS Test Panel ──
        # show this OTP. This always runs, regardless of whether the number
        # is currently matched to a known SMSNumber or assigned to an
        # agent/client, so the SMS Test Panel mirrors the Admin OTP Logs.
        # NOTE: created_at is always "now" — this matches SMSCDR.created_at
        # below and keeps backfilled/historical OTPs visible in today's
        # SMS Test Panel too (this is intentional, per admin's request).
        cdr = SMSCDR(
            number_id=sms_number.id if sms_number else None,
            range_id=matched_range_id,
            user_id=sms_number.agent_id if sms_number else None,
            client_id=sms_number.client_id if sms_number else None,
            caller_id=sender,
            destination=num_clean,
            cli=sender,
            message=message,
            created_at=entry_time,
            currency='USD',
            agent_payout=(sms_number.agent_payout or 0.0) if sms_number else 0.0,
            client_payout=(sms_number.client_payout or 0.0) if sms_number else 0.0,
            profit=((sms_number.client_payout or 0.0) - (sms_number.agent_payout or 0.0)) if sms_number else 0.0,
            sms_type='received',
            status='completed'
        )
        db.session.add(cdr)

        db.session.commit()
        log.info(f"OTP saved: {num_clean} → {otp}")


def _fetch_loop(app, provider_id, stop_event):
    session_info = None
    name = f"provider_{provider_id}"
    fetch_interval = 30

    while not stop_event.is_set():
        try:
            with app.app_context():
                from app.models.provider import Provider
                from app import db
                try:
                    provider = Provider.query.get(provider_id)
                except Exception as e:
                    log.error(f"[{name}] DB read error, will retry: {e}")
                    db.session.rollback()
                    stop_event.wait(15)
                    continue
                if not provider or not provider.is_active:
                    break
                name           = provider.name
                url            = provider.url
                ptype          = provider.ptype
                username       = provider.username
                password       = provider.password
                fetch_interval = provider.fetch_interval
        except Exception as e:
            log.error(f"[{name}] Unexpected error reading provider, will retry: {e}")
            stop_event.wait(15)
            continue

        try:
            from panel_fetchers import (
                ints_login, ints_fetch,
                ims_login, ims_fetch,
                konekta_login, konekta_fetch,
                panel_login, panel_fetch,
                new_panel_login, new_panel_fetch,
                timesms_login, timesms_fetch,
                proofsms_fetch,
                auto_login, auto_fetch,
            )

            if session_info is None:
                log.info(f"[{name}] Logging in...")
                try:
                    if ptype == "ints":
                        session_info = ints_login(name, username, password, url)
                    elif ptype == "ims":
                        session_info = ims_login(username, password, url)
                    elif ptype == "konekta":
                        session_info = konekta_login(username, password)
                    elif ptype == "standard":
                        session_info = panel_login(name, username, password, url)
                    elif ptype == "timesms":
                        session_info = timesms_login(name, username, password, url)
                    elif ptype in ("roxy", "voicegate", "numberpanel", "proofsms", "sniper"):
                        session_info = new_panel_login(name, username, password, url)
                    elif ptype in ("auto", "universal"):
                        session_info = auto_login(name, username, password, url)
                    else:
                        session_info = ints_login(name, username, password, url)
                    log.info(f"[{name}] Login OK")
                except Exception as e:
                    log.error(f"[{name}] Login failed: {e}")
                    stop_event.wait(30)
                    continue

            try:
                if ptype == "ints":
                    rows = ints_fetch(name, session_info, url)
                elif ptype == "ims":
                    rows = ims_fetch(session_info, url)
                elif ptype == "konekta":
                    rows = konekta_fetch(session_info)
                elif ptype == "standard":
                    rows = panel_fetch(session_info, url)
                elif ptype == "timesms":
                    rows = timesms_fetch(name, session_info, url)
                elif ptype in ("roxy", "voicegate", "numberpanel", "proofsms", "sniper"):
                    rows = new_panel_fetch(name, session_info, url)
                elif ptype in ("auto", "universal"):
                    rows = auto_fetch(name, session_info, url)
                else:
                    rows = ints_fetch(name, session_info, url)
            except Exception as e:
                log.error(f"[{name}] Fetch error: {e}")
                session_info = None
                stop_event.wait(15)
                continue

            if rows is None:
                log.info(f"[{name}] Session expired, re-logging...")
                session_info = None
                continue

            if rows:
                for row in rows:
                    if isinstance(row, list):
                        number  = str(row[2]) if len(row) > 2 else ""
                        sender  = str(row[3]) if len(row) > 3 else ""
                        message = str(row[5]) if len(row) > 5 else ""
                    elif isinstance(row, dict):
                        number  = str(row.get("number", ""))
                        sender  = str(row.get("cli", ""))
                        message = str(row.get("sms", ""))
                    else:
                        continue

                    if not number:
                        continue

                    if not message:
                        continue

                    # Try to pull out a numeric code, but don't drop the SMS
                    # entirely if we can't find one — some services (or
                    # unusual formats) don't match our regex, and previously
                    # those messages were silently discarded and never
                    # reached the panel at all. We still save them (with an
                    # empty OTP) so the raw message is visible and nothing
                    # gets missed.
                    otp = _detect_otp(message) or ""

                    _save_otp(app, provider_id, number, otp, sender, message)

        except Exception as e:
            log.error(f"[{name}] Loop error: {e}")
            session_info = None

        stop_event.wait(fetch_interval)

    log.info(f"[{name}] Stopped")

def start_provider(app, provider_id):
    stop_provider(provider_id)
    stop_event = threading.Event()
    _stop_events[provider_id] = stop_event
    t = threading.Thread(
        target=_fetch_loop,
        args=(app, provider_id, stop_event),
        daemon=True,
        name=f"provider_{provider_id}"
    )
    t.start()
    _threads[provider_id] = t
    log.info(f"Provider {provider_id} started")

def stop_provider(provider_id):
    if provider_id in _stop_events:
        _stop_events[provider_id].set()
        del _stop_events[provider_id]
    if provider_id in _threads:
        del _threads[provider_id]
    log.info(f"Provider {provider_id} stopped")

def is_running(provider_id):
    if provider_id not in _stop_events:
        return False
    if _stop_events[provider_id].is_set():
        return False
    t = _threads.get(provider_id)
    return t is not None and t.is_alive()

def start_all_providers(app):
    with app.app_context():
        from app.models.provider import Provider
        providers = Provider.query.filter_by(is_active=True).all()
        for p in providers:
            start_provider(app, p.id)
        log.info(f"Auto-started {len(providers)} providers")