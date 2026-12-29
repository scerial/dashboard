import json
import re
import time
from pathlib import Path

import people

ROOT = Path(__file__).resolve().parent
CARDS = ROOT.parent / 'gichul-cards'
STATE = ROOT / 'state'
EXAM = re.compile(r'[0-9]{4}-[0-9]{2}-[0-9]{2}')
VALUES = ('again', 'cue', 'known', None)
PICKS = (1, 2, 3, 4, 5, None)


def exams():
    data = json.loads((CARDS / 'data' / 'exams.json').read_text(encoding='utf-8'))
    return [{k: v for k, v in x.items() if k != 'attempt'} for x in data]


def marks_of(member, exam):
    return people.load(STATE / member['id'] / (exam + '.json'), {})


def set_mark(member, exam, number, value, at, **pick):
    number, marks = str(int(number)), marks_of(member, exam)
    was = marks.get(number, {})
    if at >= was.get('at', 0):
        marks[number] = {'v': value, 'pick': pick.get('pick', was.get('pick')), 'at': at}
        STATE.mkdir(mode=0o700, exist_ok=True)
        people.save(STATE / member['id'] / (exam + '.json'), marks)
    return marks[number]


class Library:
    def __init__(self):
        self.stamp = None
        self.exams = {}
        self.rows = {}

    def fresh(self):
        stamp = (CARDS / 'data' / 'exams.json').stat().st_mtime_ns
        if stamp != self.stamp:
            self.exams = {x['id']: x for x in exams()}
            self.rows = {}
            self.stamp = stamp
        return self

    def questions(self, exam):
        if exam not in self.rows:
            data = json.loads((CARDS / 'data' / exam / 'questions.json').read_text(encoding='utf-8'))
            self.rows[exam] = {q['id']: q for q in data}
        return self.rows[exam]

    def subject(self, exam, q):
        return next((s['name'] for s in self.exams[exam]['subjects'] if s['id'] == q['subject']), '')


def now():
    return int(time.time() * 1000)
