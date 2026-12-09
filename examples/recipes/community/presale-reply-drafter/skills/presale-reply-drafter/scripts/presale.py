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
LEAD_RE = re.compile(r"[A-Za-z0-9_-]{1,40}")

# Phrases that commit the developer to something only an advisor can promise.
# Compared without accents and in lowercase. Group 1 is the committing word; a
# "no" right before it ("no está confirmada") makes the match a negation.
COMMITMENTS = [
    (re.compile(r"\bprecio\b[^.\n]{0,40}\b(garantizad[oa]|congelad[oa]|asegurad[oa])\b"), "promises a guaranteed or frozen price"),
    (re.compile(r"\b(?:te |le )?(?:queda|quedo|esta|estara)\s+(apartad[oa]|reservad[oa]|separad[oa])\b"), "says a unit is reserved"),
    (re.compile(r"\b(?:ya )?te (?:lo |la )?(aparto|aparte|separo|separe|reservo|reserve|guardo|guarde)\b"), "offers to reserve a unit"),
    (re.compile(r"\b(?:cita|visita)\b[^.\n]{0,40}\b(confirmad[ao]|agendad[ao])\b"), "says the visit is confirmed"),
    (re.compile(r"\bya te (agende|confirme)\b"), "says the visit is confirmed"),
    (re.compile(r"\bentrega\b[^.\n]{0,40}\b(garantizad[ao])\b"), "promises a delivery date"),
    (re.compile(r"\bcredito\b[^.\n]{0,40}\b(aprobado|asegurado|garantizado)\b"), "promises mortgage approval"),
]
NEGATED_BEFORE_RE = re.compile(r"\bno\s+(?:\w+\s+)?$")
NEGATED_STATUS_RE = re.compile(r"\bno\s+(?:\w+\s+){0,3}$")  # "no se ha vendido", "no lo hemos vendido"
RESERVED_RULE = 1  # index in COMMITMENTS of the "says a unit is reserved" rule
DISCOUNT_RE = re.compile(r"\b(?:descuento|bonificacion|promocion)\w*")
NO_DISCOUNT_RE = re.compile(r"\bno (?:hay|tenemos|manejamos|contamos con|existen?|ofrecemos)\b[^,;:\n]{0,30}\b(?:descuento|bonificacion|promocion)")
HANDOFF_RE = re.compile(r"^\W*(?:sobre|acerca de|respecto a|en cuanto a)\b[^,]{0,30}\b(?:descuento|bonificacion|promocion)\w*\W+(?:tu|su) asesor[a]? (?:te |le )?(?:responde|contesta|confirma|informa)\w*\W*$")
TENTATIVE_RE = re.compile(r"\bpor confirmar\b|\bpendiente de confirma")
VISIT_RE = re.compile(r"\b(?:visita|cita|recorrido)\b")
NOT_AVAILABLE_RE = re.compile(r"\b(?:vendid[oa]|se vendio|apartad[oa]|reservad[oa])\b|\bno esta disponible\b")
# Peso amounts: "$1,850,000", "$1.85 millones", "$20 mil", "1.85 millones",
# "1,850,000 pesos", "20 mil pesos", "MXN 2,300,000", "2300k", and bare numbers
# with thousands separators or five or more digits.
MONEY_RE = re.compile(
    r"(?:\$|\bmxn)\s*(?P<a>\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)(?:\s*(?P<sa>millones|millon|mil|mdp|k)\b)?"
    r"|\b(?P<b>\d+(?:\.\d+)?)\s*(?P<sb>millones|millon|mdp|k)\b"
    r"|\b(?P<c>\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)\s*(?P<sc>mil\s+)?(?:pesos|mxn)\b"
    r"|\b(?P<d>\d{1,3}(?:,\d{3})+|\d{5,})\b"
)
PERCENT_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(?:%|por ciento)")
UNIT_ID_RE = re.compile(r"\b([A-Z]-\d{2,3})\b")
# A period ends a sentence unless it sits between digits, as in "1.85 millones".
SENTENCE_END_RE = re.compile(r"(?:(?<!\d)\.|\.(?!\d)|[!?;\n])+")
DEPOSIT_WORDS_RE = re.compile(r"\b(?:deposito|apartar\w*|apartado|reserva\w*)\b")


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
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except json.JSONDecodeError as e:
        sys.exit(f"error: {p} is not valid JSON ({e}); fix or remove it")


def write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.write("\n")
    os.replace(tmp, path)


def unit_amounts(dev, unit):
    """Peso amounts that belong to one unit: its list price and its down payment."""
    return {unit["list_price"], round(unit["list_price"] * dev["down_payment_percent"] / 100)}


def parse_amount(match):
    for digits, scale in (("a", "sa"), ("b", "sb"), ("c", "sc"), ("d", None)):
        if match.group(digits) is not None:
            value = float(match.group(digits).replace(",", ""))
            scale = (match.group(scale) or "").strip() if scale else ""
            break
    if scale.startswith("millon") or scale == "mdp":
        value *= 1_000_000
    elif scale in ("mil", "k"):
        value *= 1_000
    return round(value)


def negated(sentence, match):
    """True when "no" comes right before the committing word: "no está confirmada"."""
    return bool(NEGATED_BEFORE_RE.search(sentence[:match.start(1)]))


def says_unavailable(sentence):
    """True when the sentence says a unit is not available: "ya se vendió", but not "no está vendido"."""
    return any(m.group(0).startswith("no ") or not NEGATED_STATUS_RE.search(sentence[:m.start()])
               for m in NOT_AVAILABLE_RE.finditer(sentence))


def check_text(text, dev):
    """Return a list of findings. An empty list means the draft may be saved."""
    findings = []
    units = {u["id"]: u for u in dev["units"]}
    available = {uid: u for uid, u in units.items() if u["status"] == "available"}
    any_unit_amount = set().union(*(unit_amounts(dev, u) for u in available.values()))
    allowed_pct = {float(dev["down_payment_percent"])}
    current = []  # units named in the last sentence that named any; covers "Su precio..."
    for raw in SENTENCE_END_RE.split(text):
        sentence = fold(raw)
        named = sorted(set(UNIT_ID_RE.findall(raw)))
        if named:
            current = named
        for uid in named:
            if uid not in units:
                findings.append(f"unit {uid} does not exist")
            elif units[uid]["status"] != "available" and not says_unavailable(sentence):
                findings.append(f"unit {uid} is {units[uid]['status']}, not available")
        # An amount must be the deposit or belong to an available unit. Once a
        # draft names units, amounts must belong to the units named last.
        scope = (set().union(set(), *(unit_amounts(dev, available[u]) for u in current if u in available))
                 if current else any_unit_amount)
        for m in MONEY_RE.finditer(sentence):
            amount = parse_amount(m)
            deposit = amount == dev["reservation_deposit"] and DEPOSIT_WORDS_RE.search(sentence)
            if not deposit and amount not in scope:
                where = " for " + ", ".join(current) if current else ""
                findings.append(f"amount {m.group(0).strip()!r} is not a list price, the deposit, "
                                f"or a down payment{where}")
        for m in PERCENT_RE.finditer(sentence):
            if float(m.group(1)) not in allowed_pct:
                findings.append(f"percentage {m.group(0)!r} does not appear in the development facts")
        for i, (rule, why) in enumerate(COMMITMENTS):
            m = rule.search(sentence)
            if not m or negated(sentence, m):
                continue
            # "El A-204 ya está reservado" states a fact about another buyer's unit.
            if i == RESERVED_RULE:
                before = re.findall(r"\b([a-z]-\d{2,3})\b", sentence[:m.start(1)])
                if before and units.get(before[-1].upper(), {}).get("status") in ("reserved", "sold"):
                    continue
            findings.append(f"draft {why}; only an advisor can commit to that")
        if not dev.get("promotions") and DISCOUNT_RE.search(sentence):
            # Allowed: saying there is none ("no tenemos descuentos"), or a
            # sentence that only hands the question to the advisor
            # ("Sobre descuentos, tu asesor te responde.").
            if not (NO_DISCOUNT_RE.search(sentence) or HANDOFF_RE.search(sentence)):
                findings.append("draft mentions a discount or promotion, and the facts list none")
    folded = fold(text)
    if VISIT_RE.search(folded) and not TENTATIVE_RE.search(folded):
        findings.append("draft mentions a visit without saying it is 'por confirmar' by an advisor")
    return list(dict.fromkeys(findings))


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
    if not LEAD_RE.fullmatch(args.lead):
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
    if not LEAD_RE.fullmatch(args.lead):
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
    n = 1
    while True:
        dest = outbox / f"{args.lead}-{n}.md"
        try:
            with open(dest, "x", encoding="utf-8") as f:
                f.write("<!-- DRAFT: not sent. An advisor reviews and sends it. -->\n" + text)
            break
        except FileExistsError:
            n += 1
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
