const json = async path => {
  const res = await fetch(path);
  if (!res.ok) throw new Error(`${path} ${res.status}`);
  return res.json();
};

export const loadExams = () => json('data/exams.json');

export async function loadExam(exam) {
  const [questions, attempt] = await Promise.all([
    json(`data/${exam.questions}`),
    exam.attempt ? json(`data/${exam.attempt}`) : { answers: {} }
  ]);
  const subjects = Object.fromEntries(exam.subjects.map(s => [s.id, s.name]));
  return {
    ...exam,
    hasAttempt: Boolean(exam.attempt),
    images: `data/${exam.images}`,
    questions: questions.map(q => {
      const mine = attempt.answers[q.id] ?? null;
      const result = mine === null ? 'blank' : mine === q.answer ? 'right' : 'wrong';
      return { ...q, subjectName: subjects[q.subject], mine, result };
    })
  };
}
