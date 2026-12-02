"""Estrutura do prompt (ADR 0003)."""

import unittest
from datetime import datetime, timedelta, timezone

from assistant.prompt import build_messages

BRT = timezone(timedelta(hours=-3))
CHUNKS = [{"doc_id": "ferias", "content": "# Política de férias | Solicitação\nAs férias devem ser pedidas com 30 dias."}]


def serialize(messages):  # igual ao provider-fake
    return "".join(f"<|{m['role']}|>\n{m['content']}\n" for m in messages)


def common_prefix(a, b):
    n = 0
    while n < min(len(a), len(b)) and a[n] == b[n]:
        n += 1
    return n


class PrefixIsStable(unittest.TestCase):
    def test_two_calls_minutes_apart_share_more_than_1024_tokens(self):
        first = build_messages("boreal", "Qual a operadora do plano?", CHUNKS, None, now=datetime(2026, 9, 18, 10, 0, tzinfo=BRT))
        second = build_messages("estrela", "Outra pergunta qualquer?", [], None, now=datetime(2026, 9, 18, 10, 7, 31, tzinfo=BRT))
        shared_tokens = common_prefix(serialize(first), serialize(second)) // 4
        self.assertGreaterEqual(shared_tokens, 1024)

    def test_date_and_time_are_still_sent(self):
        messages = build_messages("boreal", "Pergunta?", CHUNKS, None, now=datetime(2026, 9, 18, 10, 7, 31, tzinfo=BRT))
        self.assertIn("Data e hora atual: 2026-09-18T10:07:31-03:00", messages[0]["content"])

    def test_answer_task_is_first_line_of_user_message(self):
        messages = build_messages("boreal", "Pergunta?", CHUNKS, None)
        self.assertTrue(messages[1]["content"].startswith("TASK: answer\nQUESTION: "))


if __name__ == "__main__":
    unittest.main()
