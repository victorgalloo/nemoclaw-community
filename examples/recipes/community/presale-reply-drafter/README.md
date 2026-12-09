<!--
  SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
  SPDX-License-Identifier: Apache-2.0
-->

# Spanish Pre-Sale Housing Reply Drafter

| Catalog field | Value |
| --- | --- |
| Description | Helps a sales advisor at a pre-sale housing development answer buyers in Spanish: a Hermes agent drafts each reply from the development's facts, checks it for invented prices and promises, and places a tentative visit hold. It has no send command or messaging integration. |
| Industry | 🏗️ AEC |
| Requirements | Docker · NemoClaw CLI · NVIDIA Endpoints API key · fictional data · drafts only, no messaging channel |
| NemoClaw | v0.1.0 |
| Harness | Hermes Unknown |
| OpenShell | 0.1.10 |

A buyer writes to a housing development in pre-sale at 10 p.m. on a Saturday
and asks for prices, the down payment, and a visit. This recipe gives the
advisor a reply draft in Spanish. A Hermes agent reads the
development's facts, writes the draft, runs a check that rejects amounts,
units, and commitments that the facts don't support, and places a tentative
visit hold. The advisor reads the draft and sends it from their own chat app.

The deployment declares no network grants and no messaging integration, and
the script has no send command, so the agent has no designed path to send a
message. The sandbox's denial of other hosts was not tested for this recipe;
see [Verification](#verification). All bundled data (development, units,
prices, slots, and advisors) is fictional.

## Screenshot

![Terminal output of scripts/demo.sh: a tentative hold, a refused double hold, a draft that fails the check with five findings, and a corrected draft saved to the outbox](docs/images/demo-run.png)

The screenshot shows `bash scripts/demo.sh`, which runs the skill script the
way the agent does, without a model. Notice the five findings on the first
draft and that only the corrected draft reaches the outbox. Expected output, abridged:

```text
$ presale.py hold --lead lead-0199 --slot S3
error: slot S3 is already held

$ presale.py check --draft bad.md
FAIL
- amount '$2,300,000' is not a list price, the deposit, or a down payment for B-102
- draft mentions a discount or promotion, and the facts list none
- draft says a unit is reserved; only an advisor can commit to that
- draft says the visit is confirmed; only an advisor can commit to that
- draft mentions a visit without saying it is 'por confirmar' by an advisor

$ presale.py save --lead lead-0142 --draft good.md
SAVED state/outbox/lead-0142-1.md
```

## At A Glance

| Question | Answer |
| --- | --- |
| Category | Community Recipe |
| Contributor or provenance | Víctor Jiménez Gallo ([@victorgalloo](https://github.com/victorgalloo)) |
| Use this when | Advisors at a housing development answer buyer messages in Spanish and you want an agent to draft replies that a person sends. |
| You will get | One Hermes sandbox that drafts replies from a facts file, rejects drafts with unsupported prices, units, or commitments, and records tentative visit holds in its workspace. |
| Runs on | A host with Docker. |
| Requires | The NemoClaw v0.1.0 CLI, Docker, the OpenShell CLI 0.1.10, `jq`, and an NVIDIA Endpoints API key from [build.nvidia.com](https://build.nvidia.com). |
| Verified on | Not yet verified with NemoClaw. The skill script, its tests, and the schema check ran with Python 3.14 on Linux on 2026-12-08. |
| Evidence level | local/static |
| Support and maturity | Best-effort community support under the repository [support policy](../../../../SUPPORT.md). |
| External access, data, and actions | Prompts, including the buyer messages that the advisor pastes, go to NVIDIA Endpoints (`integrate.api.nvidia.com`), which can incur usage charges. The agent writes only to its sandbox workspace and sends nothing. |
| Start here | [Quickstart](#quickstart) |
| Confirm success | [Verification](#verification) |

## Quickstart

Nobody has run these steps for this recipe yet. They adapt the
[NV Tech Assistant Agent Configs recipe](../../nvidia/nv-tech-assistant-agent-configs/README.md),
which was verified live with NemoClaw v0.1.0-rc.4 and its OpenClaw image, to
NemoClaw v0.1.0 and the Hermes image that v0.1.0 lists.
Run them from this directory on the host that runs Docker.

1. Install the NemoClaw v0.1.0 CLI and put it on `PATH`, following
   [Installing the CLI](https://github.com/NVIDIA/NemoClaw/blob/v0.1.0/docs/get-started/install.md).

2. Pull the Hermes agent image. The plan reads the image from your Docker engine.

   ```bash
   docker pull ghcr.io/nvidia/nemoclaw/v1/hermes@sha256:afc4eef5866e2d717fd9a2e7d2d28368b8adde107770af030f9863140a1a2359
   ```

3. On Docker Desktop for macOS, change `engine` in `nemoclaw.yaml` to
   `unix:///Users/YOU/.docker/run/docker.sock`, with your user name.

4. Put your API key in `.env`, which Git ignores, and load it. Prompts go to
   NVIDIA Endpoints when you ask for a draft.

   ```bash
   cp .env.example .env   # then set NVIDIA_INFERENCE_API_KEY
   set -a; . ./.env; set +a
   ```

5. Preview the deployment and note the `OpenShell workspace` that it reports:

   ```bash
   nemoclaw plan nemoclaw.yaml
   ```

6. Create the skill volume for that workspace and copy the skill into it.
   Replace `WORKSPACE` with the value from step 5.

   ```bash
   docker volume create \
     --label openshell.ai/sandbox-attachable=true \
     --label openshell.ai/sandbox-attachable-workspace=WORKSPACE \
     presale-reply-drafter-skills
   docker run --rm --user 0 --entrypoint cp \
     -v presale-reply-drafter-skills:/skills -v "$PWD/skills:/src:ro" \
     ghcr.io/nvidia/nemoclaw/v1/hermes@sha256:afc4eef5866e2d717fd9a2e7d2d28368b8adde107770af030f9863140a1a2359 \
     -R /src/. /skills/
   ```

7. Create the gateway, provider, and sandbox, and start the agent:

   ```bash
   nemoclaw apply nemoclaw.yaml
   ```

## Asking for a Draft

Paste the buyer's message and give the lead a short reference. Do not use the
buyer's name or phone number as the reference.

```bash
unset OPENSHELL_GATEWAY
export OPENSHELL_GATEWAY_ENDPOINT=http://127.0.0.1:17673
export OPENSHELL_WORKSPACE=WORKSPACE
RUNTIME_ID=$(nemoclaw plan -o json --progress off --non-interactive nemoclaw.yaml \
  | jq -er '.agents["presale-reply-drafter"].runtimeId')
jq -n --arg msg 'Hola, vi el anuncio. ¿Cuánto cuesta el de 3 recámaras y qué enganche piden? ¿Puedo ir el sábado en la mañana?' \
  '"Use the presale-reply-drafter skill. Lead reference: lead-0142. Buyer message: " + $msg' \
  | openshell sandbox exec -n presale-reply-drafter --no-tty -- \
      fabric-agent-ctl invoke --agent main --runtime-id "$RUNTIME_ID" --input - \
  | jq -r '.result.output.response'
```

Read the saved draft and the holds:

```bash
openshell sandbox exec -n presale-reply-drafter --no-tty -- \
  sh -c 'cat /sandbox/workspace/presale/outbox/*.md /sandbox/workspace/presale/holds.json'
```

## How It Works

- `nemoclaw.yaml` declares a NemoClaw-managed gateway on the local Docker
  engine, an NVIDIA Endpoints provider, and one Hermes sandbox using
  `nvidia/nemotron-3.5-super-vl-120b-a12b`. The provider block matches the
  [NV Tech Assistant Agent Configs recipe](../../nvidia/nv-tech-assistant-agent-configs/README.md),
  where NemoClaw registers the key from `NVIDIA_INFERENCE_API_KEY` with
  OpenShell and the sandbox does not receive it. This recipe did not verify
  that with the Hermes image.
- The network uses the `isolated` tier with no grants. Apart from the inference
  endpoint that NemoClaw grants, every destination is denied, including any
  messaging service. The deployment has no messaging integration.
- The skill in [`skills/presale-reply-drafter`](skills/presale-reply-drafter/SKILL.md)
  is mounted read-only at `/sandbox/skills`. Its script,
  [`presale.py`](skills/presale-reply-drafter/scripts/presale.py), uses the Python
  standard library and has five commands: `facts`, `slots`, `hold`, `check`, and
  `save`. None of them sends a message.
- `check` reads the draft sentence by sentence with fixed patterns. It
  rejects an amount that is not the deposit or the list price or down payment
  of an available unit (of the unit named last, once the draft names one); a
  percentage other than the down payment; a unit that is missing, or
  reserved or sold unless the sentence says so; a discount that the facts
  don't list; wording that commits the developer to a price, a reservation, a
  confirmed visit, a delivery date, or a mortgage approval, unless the sentence
  negates it; and a visit without `por confirmar`. `save` runs the same check
  and writes only passing drafts, marked as not sent, without overwriting an
  earlier draft.
- `hold` records a tentative hold in `/sandbox/workspace/presale/holds.json`,
  one slot per lead and one lead per slot. The advisor confirms the visit with
  the buyer.

To use your own development, replace the two files in
`skills/presale-reply-drafter/data/` and copy the skill into the volume again.

## Verification

**Evidence level:** local/static

Run from this directory:

```bash
bash scripts/verify.sh
bash scripts/demo.sh
```

To also validate `nemoclaw.yaml` against the NemoClaw v0.1.0 schema, download
[`nemoclaw-v1alpha1.schema.json`](https://raw.githubusercontent.com/NVIDIA/NemoClaw/v0.1.0/schemas/nemoclaw-v1alpha1.schema.json)
and pass it with `--schema`. The schema check needs the PyYAML and `jsonschema`
Python packages.

```bash
bash scripts/verify.sh --schema nemoclaw-v1alpha1.schema.json
```

**Expected result:**

```text
Ran 32 tests in 4.5s
OK
== network policy
isolated tier, no grants or policy
== schema
nemoclaw.yaml matches the schema
PASS: presale-reply-drafter static verification
```

**This verifies:** the skill script's facts, holds, check, and save behavior on
the fictional data; that the script has no send command; that `nemoclaw.yaml`
declares the isolated tier without grants; and, with `--schema`, that
`nemoclaw.yaml` matches the NemoClaw v0.1.0 schema.

**This does not verify:** `nemoclaw plan` or `nemoclaw apply`, that Hermes
loads the skill from the volume, that the Hermes terminal tool can run
`python3` in the image, a draft written by the model, the sandbox's denial of
other hosts, or draft quality. The check matches patterns in Spanish
text and can miss a commitment worded another way.

## Cleanup

Destroy the deployment from this directory:

```bash
nemoclaw destroy
docker volume rm presale-reply-drafter-skills
```

The sandbox workspace, including drafts and holds, is deleted with the sandbox.
Copy anything you want to keep before you destroy it.

Destroy retains the gateway's storage and the `.nemoclaw` state directory. To
remove them, see
[Removing Retained Resources](https://github.com/NVIDIA/NemoClaw/blob/v0.1.0/docs/build-deploy/usage.md#removing-retained-resources).

## Known Limitations

- Evidence is local/static: see [Verification](#verification).
- The agent does not connect to WhatsApp or another chat app. An advisor pastes
  the buyer's message and sends the reply.
- `check` covers amounts in pesos written as `$1,850,000`, `1.85 millones`,
  `$20 mil`, `1,850,000 pesos`, `MXN 2,300,000`, or `2300k`, percentages, unit
  IDs like `A-101`, and a fixed list of Spanish phrases. It does not read
  amounts written in words, and when one sentence names several units it
  checks each amount against all of them. It is a guard, not a review: a
  commitment worded another way passes.
- Holds live in the sandbox workspace and are not synced to a calendar.
- `metadata.uid` in `nemoclaw.yaml` is `e666fd5c-547a-4087-8ea3-bab13422b397`. Change it if you deploy more than one copy.

## Layout

```text
nemoclaw.yaml                         Agent Configs deployment
skills/presale-reply-drafter/SKILL.md Skill instructions for the agent
skills/presale-reply-drafter/scripts/presale.py
skills/presale-reply-drafter/data/    Fictional development and visit slots
tests/test_presale.py                 Behavior tests for presale.py
scripts/verify.sh                     Static checks
scripts/demo.sh                       Script walkthrough without a model
```
