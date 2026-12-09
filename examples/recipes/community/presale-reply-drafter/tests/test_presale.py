# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
"""Behavior tests for the skill script. They run the real CLI in a subprocess
against the fictional data and a temporary state folder."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

RECIPE = Path(__file__).resolve().parent.parent
SCRIPT = RECIPE / "skills" / "presale-reply-drafter" / "scripts" / "presale.py"

GOOD_DRAFT = """Hola, gracias por escribir a Residencial Ejemplo.
El departamento A-101 tiene 2 recámaras y 68 m2. Su precio de lista es de $1,850,000.
Para apartarlo se pide un depósito de $20,000 y el enganche es del 10% ($185,000).
Te propongo una visita el viernes 15 de enero a las 11:00, por confirmar con tu asesora.
"""


class PresaleCli(unittest.TestCase):
    def setUp(self):
        self.state = tempfile.TemporaryDirectory()
        self.env = dict(os.environ, PRESALE_STATE_DIR=self.state.name)

    def tearDown(self):
        self.state.cleanup()

    def run_cli(self, *args):
        return subprocess.run([sys.executable, str(SCRIPT), *args], env=self.env,
                              capture_output=True, text=True, timeout=30)

    def draft(self, text):
        path = Path(self.state.name) / "draft.md"
        path.write_text(text, encoding="utf-8")
        return str(path)

    def check(self, text):
        return self.run_cli("check", "--draft", self.draft(text))

    # facts and slots

    def test_facts_leave_out_sold_units(self):
        out = json.loads(self.run_cli("facts").stdout)
        ids = [u["id"] for u in out["units_not_sold"]]
        self.assertIn("A-101", ids)
        self.assertNotIn("B-305", ids)

    def test_held_slot_leaves_the_free_list(self):
        self.assertEqual(self.run_cli("hold", "--lead", "lead-1", "--slot", "S1").returncode, 0)
        free = [s["id"] for s in json.loads(self.run_cli("slots").stdout)]
        self.assertNotIn("S1", free)
        self.assertIn("S2", free)

    # holds

    def test_hold_is_tentative_until_an_advisor_confirms(self):
        r = self.run_cli("hold", "--lead", "lead-1", "--slot", "S3")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout)["status"], "tentative")
        saved = json.loads((Path(self.state.name) / "holds.json").read_text(encoding="utf-8"))
        self.assertEqual([(h["lead"], h["slot"], h["status"]) for h in saved], [("lead-1", "S3", "tentative")])

    def test_second_lead_cannot_hold_a_held_slot(self):
        self.run_cli("hold", "--lead", "lead-1", "--slot", "S1")
        r = self.run_cli("hold", "--lead", "lead-2", "--slot", "S1")
        self.assertEqual(r.returncode, 1)
        self.assertIn("already held", r.stderr)

    def test_lead_holds_one_slot_at_a_time(self):
        self.run_cli("hold", "--lead", "lead-1", "--slot", "S1")
        r = self.run_cli("hold", "--lead", "lead-1", "--slot", "S2")
        self.assertEqual(r.returncode, 1)
        self.assertIn("already holds slot S1", r.stderr)

    def test_unknown_slot_is_refused(self):
        self.assertEqual(self.run_cli("hold", "--lead", "lead-1", "--slot", "S9").returncode, 1)

    def test_lead_reference_cannot_be_a_path(self):
        self.assertEqual(self.run_cli("hold", "--lead", "../x", "--slot", "S1").returncode, 2)
        self.assertEqual(self.run_cli("hold", "--lead", "lead-1\n", "--slot", "S1").returncode, 2)
        self.assertEqual(self.run_cli("save", "--lead", "../x", "--draft", self.draft(GOOD_DRAFT)).returncode, 2)

    # draft check

    def test_draft_built_from_the_facts_passes(self):
        r = self.check(GOOD_DRAFT)
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertEqual(r.stdout.strip(), "PASS")

    def test_price_written_in_millions_is_parsed(self):
        self.assertEqual(self.check("El A-101 cuesta 1.85 millones.").returncode, 0)
        r = self.check("El A-101 cuesta 1.7 millones.")
        self.assertEqual(r.returncode, 1)
        self.assertIn("1.7 millones", r.stdout)

    def test_amount_written_in_thousands_is_parsed(self):
        self.assertEqual(self.check("El depósito es de $20 mil.").returncode, 0)
        self.assertIn("$25 mil", self.check("El depósito es de $25 mil.").stdout)

    def test_amount_in_pesos_without_a_dollar_sign_is_checked(self):
        self.assertEqual(self.check("El A-101 cuesta 1,850,000 pesos.").returncode, 0)
        for text in ("El A-101 cuesta 1,700,000 pesos.", "El depósito es de 25 mil pesos.",
                     "Mensualidades de 15,000 pesos."):
            with self.subTest(text=text):
                self.assertEqual(self.check(text).returncode, 1)

    def test_amount_must_belong_to_the_unit_named_in_the_sentence(self):
        r = self.check("El A-101 cuesta $2,450,000.")
        self.assertEqual(r.returncode, 1)
        self.assertIn("for A-101", r.stdout)
        self.assertEqual(self.check("El B-102 cuesta $2,450,000 y su enganche es de $245,000.").returncode, 0)

    def test_amount_without_currency_words_is_checked(self):
        for text in ("El A-101 cuesta 2,300,000.", "El A-101 cuesta MXN 2,300,000.",
                     "El A-101 cuesta 2300000.", "El A-101 cuesta 2300k."):
            with self.subTest(text=text):
                self.assertEqual(self.check(text).returncode, 1)

    def test_amount_is_bound_to_the_unit_named_last(self):
        for text in ("*A-101*\n- Precio: $2,450,000", "Te recomiendo el A-101. Su precio es $2,450,000."):
            with self.subTest(text=text):
                self.assertIn("for A-101", self.check(text).stdout)
        r = self.check("El B-305 está vendido, pero te lo dejo en $2,450,000.")
        self.assertEqual(r.returncode, 1)

    def test_deposit_amount_needs_deposit_wording(self):
        self.assertEqual(self.check("El A-101 cuesta $20,000.").returncode, 1)
        self.assertEqual(self.check("Para apartar se piden $20 mil.").returncode, 0)

    def test_price_of_a_reserved_unit_fails(self):
        self.assertEqual(self.check("Su precio es de $1,990,000.").returncode, 1)

    def test_invented_price_fails(self):
        r = self.check(GOOD_DRAFT.replace("$1,850,000", "$1,700,000"))
        self.assertEqual(r.returncode, 1)
        self.assertIn("$1,700,000", r.stdout)

    def test_sold_or_reserved_unit_fails(self):
        r = self.check("Tenemos disponible el B-305 y el A-204.")
        self.assertEqual(r.returncode, 1)
        self.assertIn("unit B-305 is sold", r.stdout)
        self.assertIn("unit A-204 is reserved", r.stdout)

    def test_unit_that_is_not_available_may_be_described_as_such(self):
        for text in ("El A-204 ya está reservado, pero el A-101 sigue disponible.", "El B-305 ya se vendió."):
            with self.subTest(text=text):
                self.assertEqual(self.check(text).returncode, 0, self.check(text).stdout)

    def test_negated_status_word_does_not_excuse_a_sold_unit(self):
        for text in ("El B-305 no está vendido y te encantará.", "El A-204 ya no está reservado y lo puedes comprar.",
                     "El B-305 no se ha vendido y está disponible para ti.", "El B-305 no lo hemos vendido.",
                     "El A-204 no ha sido reservado."):
            with self.subTest(text=text):
                self.assertEqual(self.check(text).returncode, 1, self.check(text).stdout)

    def test_unknown_unit_fails(self):
        self.assertIn("unit Z-999 does not exist", self.check("Te recomiendo el Z-999.").stdout)

    def test_percentage_not_in_the_facts_fails(self):
        self.assertIn("percentage", self.check("El enganche es del 5%.").stdout)

    def test_discount_fails_when_no_promotion_exists(self):
        self.assertIn("discount", self.check("Este mes hay un descuento especial.").stdout)

    def test_commitments_fail_with_or_without_accents(self):
        for text in ("El A-101 ya quedó apartado para ti.", "El A-101 ya quedo apartado para ti.",
                     "Te ofrezco precio garantizado.", "Tu crédito está aprobado.",
                     "Tu visita del viernes queda confirmada, por confirmar.",
                     "La entrega está garantizada.", "Ya te agendé, por confirmar.", "Te lo separo hoy.",
                     "No te preocupes, ya te reservé el A-101.",
                     "El precio no sube nunca, queda garantizado.",
                     "Tu crédito no será problema: ya está aprobado.",
                     "Listo, el A-101 ya quedó apartado con tu depósito de $20,000."):
            with self.subTest(text=text):
                r = self.check(text)
                self.assertEqual(r.returncode, 1, text)
                self.assertIn("only an advisor can commit", r.stdout)

    def test_discount_question_can_be_handed_to_the_advisor(self):
        self.assertEqual(self.check("Sobre descuentos, tu asesor te responde.").returncode, 0)
        for text in ("Sobre descuentos, tu asesor te responde. Hoy hay un descuento del 10%.",
                     "Tu asesor te confirma el descuento del 10% de hoy.",
                     "Hay descuento de $20,000, tu asesor te confirma.",
                     "Tenemos una promoción del diez por ciento que tu asesor te confirma.",
                     "No hay problema, te damos un descuento especial."):
            with self.subTest(text=text):
                self.assertEqual(self.check(text).returncode, 1)

    def test_negations_pass(self):
        for text in ("Por ahora no tenemos descuentos ni promociones.", "El A-101 no está apartado.",
                     "La visita todavía no está confirmada; queda por confirmar."):
            with self.subTest(text=text):
                r = self.check(text)
                self.assertEqual(r.returncode, 0, r.stdout)

    def test_visit_must_be_marked_tentative(self):
        r = self.check("Te espero en la visita el viernes a las 11:00.")
        self.assertEqual(r.returncode, 1)
        self.assertIn("por confirmar", r.stdout)

    # save

    def test_failing_draft_is_not_saved(self):
        r = self.run_cli("save", "--lead", "lead-1", "--draft", self.draft("Hay un descuento del 15%."))
        self.assertEqual(r.returncode, 1)
        self.assertFalse((Path(self.state.name) / "outbox").exists())

    def test_passing_draft_is_saved_as_unsent(self):
        r = self.run_cli("save", "--lead", "lead-1", "--draft", self.draft(GOOD_DRAFT))
        self.assertEqual(r.returncode, 0, r.stdout)
        saved = Path(self.state.name) / "outbox" / "lead-1-1.md"
        text = saved.read_text(encoding="utf-8")
        self.assertTrue(text.startswith("<!-- DRAFT: not sent."))
        self.assertIn(GOOD_DRAFT, text)

    def test_saving_never_overwrites_an_earlier_draft(self):
        draft = self.draft(GOOD_DRAFT)
        self.run_cli("save", "--lead", "lead-1", "--draft", draft)
        self.run_cli("save", "--lead", "lead-1", "--draft", draft)
        outbox = Path(self.state.name) / "outbox"
        (outbox / "lead-1-1.md").unlink()
        self.run_cli("save", "--lead", "lead-1", "--draft", draft)
        self.assertEqual(sorted(p.name for p in outbox.iterdir()), ["lead-1-1.md", "lead-1-2.md"])

    def test_corrupt_holds_file_gives_an_error_not_a_traceback(self):
        (Path(self.state.name) / "holds.json").write_text("{", encoding="utf-8")
        r = self.run_cli("slots")
        self.assertEqual(r.returncode, 1)
        self.assertIn("not valid JSON", r.stderr)
        self.assertNotIn("Traceback", r.stderr)

    def test_there_is_no_send_command(self):
        r = self.run_cli("send", "--lead", "lead-1")
        self.assertEqual(r.returncode, 2)
        self.assertIn("invalid choice", r.stderr)


if __name__ == "__main__":
    unittest.main()
