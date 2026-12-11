You grade one code-review finding against a known bug. Decide if the finding locates the bug.

Known bug (answer key):
{{KEY}}

Finding:
{{FINDING}}

Answer "match" only if the finding describes the same defect as the key: the same wrong behavior, in the code the key names. Judge the finding's own text. Do not credit it for being in the right file.

Answer "no_match" when the finding:
- names a different defect, even one in the same function
- is generic advice (add tests, rename, add comments, handle errors) with no link to the key's behavior
- points near the bug but describes a symptom the key does not describe
- is too vague to say which behavior is wrong

Reply with one line of JSON and nothing else:
{"verdict": "match" or "no_match", "reason": "one short sentence"}
