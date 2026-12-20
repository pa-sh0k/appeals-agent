# Search check

Date: 2026-12-20T18:46:19. Questions: `evals/search_questions.yaml` (25).
The search is SQLite FTS5 with BM25 on Russian stems. The category of the appeal gives a boost, not a filter.

| Search | recall@5 | questions with a hit in top 5 | MRR |
|---|---|---|---|
| With the category boost (as the agent searches) | 0.90 | 23/25 | 0.84 |
| No category (`wide: true`) | 0.90 | 23/25 | 0.81 |

## Questions with a miss

- «нет денег сразу заплатить налог, можно ли платить частями»: expected debt-deferral; top 5: debt-single-account, control-violation-report, ndfl-desk-audit-term, debt-penalties, reporting-how-to-file
- «в налоговую прислали вопрос о пенсии, куда его перешлют»: expected outside-fns-forwarding, 59-fz-st8-2; top 5: outside-fns-forwarding, 59-fz-st13-3, control-violation-report, 59-fz-st5-2, 59-fz-st6-2
- «за сколько дней госорган обязан ответить на письменное обращение»: expected 59-fz-st12-1; top 5: 59-fz-st11-4, 59-fz-st11-1, 59-fz-st11-3, 59-fz-st11-7, 59-fz-st10-3
