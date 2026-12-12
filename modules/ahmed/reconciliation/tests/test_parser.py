import unittest
from datetime import date
from decimal import Decimal

from reconciliation.domain.models import SettlementStatus
from reconciliation.domain.parser import (
    SettlementFormatError,
    parse_settlement_csv,
    parse_settlement_filename,
)

CSV = """reference,amount,status,settled_at
PAY-2026-AAA,350.00,PAID,2026-12-11T20:01:00
PAY-2026-BBB,120.50,failed,2026-12-11T20:02:00
"""


class ParserTest(unittest.TestCase):
    def test_parses_lines_with_exact_decimals_and_case_insensitive_status(self):
        f = parse_settlement_csv(CSV, "electro-1", date(2026, 12, 11))
        self.assertEqual([(x.reference, x.amount, x.status) for x in f.lines],
                         [("PAY-2026-AAA", Decimal("350.00"), SettlementStatus.PAID),
                          ("PAY-2026-BBB", Decimal("120.50"), SettlementStatus.FAILED)])
        self.assertEqual((f.biller, f.date, f.rejected_lines),
                         ("electro-1", date(2026, 12, 11), ()))

    def test_bad_lines_are_collected_with_line_number_and_reason_not_fatal(self):
        text = CSV + ("PAY-2026-CCC,abc,PAID\nPAY-2026-DDD,10.00,MAYBE\n"
                      "PAY-2026-EEE,-5.00,PAID\n,1.00,PAID\n")
        f = parse_settlement_csv(text, "electro-1", date(2026, 12, 11))
        self.assertEqual(len(f.lines), 2)
        self.assertEqual([n for n, _, _ in f.rejected_lines], [4, 5, 6, 7])

    def test_missing_required_column_rejects_the_whole_file(self):
        with self.assertRaises(SettlementFormatError):
            parse_settlement_csv("reference,amount\nPAY-1,10.00\n", "electro-1", date(2026, 12, 11))

    def test_empty_file_is_rejected(self):
        with self.assertRaises(SettlementFormatError):
            parse_settlement_csv("", "electro-1", date(2026, 12, 11))

    def test_filename_convention_gives_biller_and_date(self):
        self.assertEqual(parse_settlement_filename("settlement_electro-1_20261211.csv"),
                         ("electro-1", date(2026, 12, 11)))
        self.assertIsNone(parse_settlement_filename("notes.txt"))
        self.assertIsNone(parse_settlement_filename("settlement_electro-1_20261399.csv"))
