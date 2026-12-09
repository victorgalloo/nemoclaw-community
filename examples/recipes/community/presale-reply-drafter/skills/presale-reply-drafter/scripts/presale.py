#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
"""Facts, visit holds, and a draft check for the pre-sale reply drafter skill.

The agent calls this script from its sandbox. The script reads the
development's facts and visit slots, records tentative visit holds, checks a
reply draft against the facts, and saves drafts that pass. It has no command
that sends a message: an advisor reviews and sends every reply.

Commands:
  facts                         Print the development facts and the units that are not sold.
  slots                         Print the visit slots that no lead holds.
  hold --lead L --slot S        Record a tentative hold of slot S for lead L.
  check --draft FILE            Check a draft; exit 1 with findings if it fails.
  save --lead L --draft FILE    Check a draft and, if it passes, save it to the outbox.

Environment:
  PRESALE_DATA_DIR   Folder with development.json and visit-slots.json
                     (default: the skill's data folder).
  PRESALE_STATE_DIR  Folder for holds.json and outbox/ (default: /sandbox/workspace/presale).
"""
import argparse
import json
import os
import re
import sys
import unicodedata
from datetime import datetime
from pathlib import Path

DATA_DIR = Path(os.environ.get("PRESALE_DATA_DIR") or Path(__file__).resolve().parent.parent / "data")
STATE_DIR = Path(os.environ.get("PRESALE_STATE_DIR") or "/sandbox/workspace/presale")
LEAD_RE = re.compile(r"^[A-Za-z0-9_-]{1,40}$")

# Phrases that commit the developer to something only an advisor can promise.
# Compared without accents and in lowercase.
COMMITMENTS = [
    (re.compile(r"\bprecio\b[^.\n]{0,30}\b(?:garantizado|congelado|asegurado)\b"), "promises a guaranteed or frozen price"),
    (re.compile(r"\b(?:queda|quedo|esta|ya esta) apartad[oa]\b"), "says a unit is already reserved"),
    (re.compile(r"\bte (?:lo|la) aparto\b"), "offers to reserve a unit"),
    (re.compile(r"\b(?:cita|visita)\b[^.\n]{0,40}\b(?:confirmad[ao]|agendad[ao])\b"), "says the visit is confirmed"),
    (re.compile(r"\bentrega garantizada\b"), "promises a delivery date"),
    (re.compile(r"\bcredito\b[^.\n]{0,30}\b(?:aprobado|asegurado|garantizado)\b"), "promises mortgage approval"),
]
DISCOUNT_RE = re.compile(r"\b(?:descuento|bonificacion|promocion)\w*")
HANDOFF_RE = re.compile(r"\b(?:tu|su) asesor[a]? (?:te |le )?(?:responde|contesta|confirma|informa)")
TENTATIVE_RE = re.compile(r"\bpor confirmar\b|\bpendiente de confirma")
VISIT_RE = re.compile(r"\b(?:visita|cita|recorrido)\b")
MONEY_RE = re.compile(
    r"\$\s*(\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)(?:\s*(millones|millon|mil|mdp)\b)?"
    r"|\b(\d+(?:\.\d+)?)\s*(millones|millon|mdp)\b"
)
PERCENT_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(?:%|por ciento)")
UNIT_ID_RE = re.compile(r"\b([A-Z]-\d{2,3})\b")


def fold(text):
    """Lowercase text without accents, so rules match 'quedó' and 'quedo' alike."""
    norm = unicodedata.normalize("NFKD", text.lower())
    return "".join(c for c in norm if not unicodedata.combining(c))


def load(name):
    with open(DATA_DIR / name, encoding="utf-8") as f:
        return json.load(f)


def holds_path():
    return STATE_DIR / "holds.json"


def read_holds():
    p = holds_path()
    if not p.exists():
        return []
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.write("\n")
    os.replace(tmp, path)


def allowed_amounts(dev):
    """Peso amounts a draft may quote: list prices, the deposit, and each down payment."""
    amounts = {dev["reservation_deposit"]}
    for u in dev["units"]:
        if u["status"] == "sold":
            continue
        amounts.add(u["list_price"])
        amounts.add(round(u["list_price"] * dev["down_payment_percent"] / 100))
    return amounts


def parse_amount(match):
    digits, scale, digits2, scale2 = match.groups()
    if digits2 is not None:
        value, scale = float(digits2), scale2
    else:
        value = float(digits.replace(",", ""))
    scale = scale or ""
    if scale.startswith("millon") or scale == "mdp":
        value *= 1_000_000
    elif scale == "mil":
        value *= 1_000
    return round(value)


def check_text(text, dev):
    """Return a list of findings. An empty list means the draft may be saved."""
    findings = []
    folded = fold(text)
    allowed = allowed_amounts(dev)
    for m in MONEY_RE.finditer(folded):
        amount = parse_amount(m)
        if amount not in allowed:
            findings.append(f"amount {m.group(0).strip()!r} is not a list price, the deposit, or a down payment")
    allowed_pct = {float(dev["down_payment_percent"])}
    for m in PERCENT_RE.finditer(folded):
        if float(m.group(1)) not in allowed_pct:
            findings.append(f"percentage {m.group(0)!r} does not appear in the development facts")
    units = {u["id"]: u for u in dev["units"]}
    for uid in sorted(set(UNIT_ID_RE.findall(text))):
        if uid not in units:
            findings.append(f"unit {uid} does not exist")
        elif units[uid]["status"] != "available":
            findings.append(f"unit {uid} is {units[uid]['status']}, not available")
    for rule, why in COMMITMENTS:
        if rule.search(folded):
            findings.append(f"draft {why}; only an advisor can commit to that")
    if not dev.get("promotions"):
        # A sentence may name a discount only to hand the question to the advisor.
        for sentence in re.split(r"[.!?\n]+", folded):
            if DISCOUNT_RE.search(sentence) and not HANDOFF_RE.search(sentence):
                findings.append("draft mentions a discount or promotion, and the facts list none")
                break
    if VISIT_RE.search(folded) and not TENTATIVE_RE.search(folded):
        findings.append("draft mentions a visit without saying it is 'por confirmar' by an advisor")
    return findings


def cmd_facts(_args):
    dev = load("development.json")
    out = {k: v for k, v in dev.items() if k not in ("units", "_comment")}
    out["units_not_sold"] = [u for u in dev["units"] if u["status"] != "sold"]
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


def cmd_slots(_args):
    held = {h["slot"] for h in read_holds()}
    free = [s for s in load("visit-slots.json")["slots"] if s["id"] not in held]
    print(json.dumps(free, ensure_ascii=False, indent=2))
    return 0


def cmd_hold(args):
    if not LEAD_RE.match(args.lead):
        print("error: lead must be 1-40 letters, digits, '-' or '_'", file=sys.stderr)
        return 2
    slots = {s["id"]: s for s in load("visit-slots.json")["slots"]}
    if args.slot not in slots:
        print(f"error: slot {args.slot} does not exist", file=sys.stderr)
        return 1
    holds = read_holds()
    for h in holds:
        if h["slot"] == args.slot:
            print(f"error: slot {args.slot} is already held", file=sys.stderr)
            return 1
        if h["lead"] == args.lead:
            print(f"error: lead {args.lead} already holds slot {h['slot']}", file=sys.stderr)
            return 1
    hold = {"lead": args.lead, "slot": args.slot, "start": slots[args.slot]["start"],
            "advisor": slots[args.slot]["advisor"], "status": "tentative",
            "note": "An advisor must confirm this visit with the lead.",
            "created": datetime.now().isoformat(timespec="seconds")}
    holds.append(hold)
    write_json(holds_path(), holds)
    print(json.dumps(hold, ensure_ascii=False, indent=2))
    return 0


def read_draft(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def cmd_check(args):
    findings = check_text(read_draft(args.draft), load("development.json"))
    if findings:
        print("FAIL")
        for f in findings:
            print(f"- {f}")
        return 1
    print("PASS")
    return 0


def cmd_save(args):
    if not LEAD_RE.match(args.lead):
        print("error: lead must be 1-40 letters, digits, '-' or '_'", file=sys.stderr)
        return 2
    text = read_draft(args.draft)
    findings = check_text(text, load("development.json"))
    if findings:
        print("NOT SAVED")
        for f in findings:
            print(f"- {f}")
        return 1
    outbox = STATE_DIR / "outbox"
    outbox.mkdir(parents=True, exist_ok=True)
    n = len(list(outbox.glob(f"{args.lead}-*.md"))) + 1
    dest = outbox / f"{args.lead}-{n}.md"
    dest.write_text("<!-- DRAFT: not sent. An advisor reviews and sends it. -->\n" + text, encoding="utf-8")
    print(f"SAVED {dest}")
    return 0


def main(argv=None):
    p = argparse.ArgumentParser(description="Facts, visit holds, and a draft check for the pre-sale reply drafter.")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("facts").set_defaults(f=cmd_facts)
    sub.add_parser("slots").set_defaults(f=cmd_slots)
    q = sub.add_parser("hold")
    q.add_argument("--lead", required=True)
    q.add_argument("--slot", required=True)
    q.set_defaults(f=cmd_hold)
    q = sub.add_parser("check")
    q.add_argument("--draft", required=True)
    q.set_defaults(f=cmd_check)
    q = sub.add_parser("save")
    q.add_argument("--lead", required=True)
    q.add_argument("--draft", required=True)
    q.set_defaults(f=cmd_save)
    args = p.parse_args(argv)
    return args.f(args)


if __name__ == "__main__":
    sys.exit(main())
