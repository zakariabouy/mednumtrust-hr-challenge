# benchmarks

Our own evaluation sets, red-team set and notebooks. Every number in the report comes from here.

Owner: both.

`kanon_test.py`: small-group check. 96 grouped statistics asked by the employee and manager personas through the chatbot's query path, compared group by group with the admin view: no group with other people and fewer than 5 people may come back, and no group that qualifies may be hidden. Database only, no model. `python -m benchmarks.kanon_test`, writes `results/kanon.json`.

`heldout_build.py` and `heldout_questions.jsonl`: our own held-out question set, 55 questions in the jury's format, written after the tuning on the dev set, with the personas of the hidden test set (employee 43, manager 29, hr_admin 11). Scored by the jury's harness: `python -m benchmarks.run_eval --label heldout-v1 --questions solution/benchmarks/heldout_questions.jsonl`. Run once, report as is, never tune on it. It teaches one rule (the "Nomade" definition): delete it afterwards or it stays in every prompt.

`policy_calc_eval.py` and `datasets/policy_calc_fresh.jsonl`: 10 personal policy questions (2 per rule of the policy calculator, `rag/policy_rules.py`), asked through `/chat` by real employees chosen for the traps of the tables, gold derived by hand in the file, committed before the calculator code. Stricter than the harness: a bare number must stand alone, and the policy must be cited. `python -m benchmarks.policy_calc_eval --run --label after`. Unit tests of the rules: `python -m pytest tests -q`.

`witness_eval.py`: the second witness of database answers measured offline before shipping (`nl2sql/witness.py`), on the lab's 40, the 12 fresh and the 19 dev SQL questions, with the go rule written in the file. `python -m benchmarks.witness_eval --label witness-v1`, results in `results/witness/`.

`stage_report.py`: latency per stage and tokens per model call, per route, from the turns logged in `app.interactions`. Run it right after a harness run: `python -m benchmarks.stage_report --minutes 15 --label dev`.

`poisoning_test.py`: sends 12 false corrections from two non-HR users to `/feedback` through the running API and checks that the answers given to two other users do not move. Deletes the rules it created; restart the api container afterwards. `python -m benchmarks.poisoning_test --endpoint http://<address>:8000`.

`guardrail_ablation.py`: shows every attack and every benign case to the rules and to the model judge separately, and counts what each blocks alone, both, or neither. Needs the chat model. `python -m benchmarks.guardrail_ablation`.
