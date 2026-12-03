# Tasks

- [x] 1.1 Add `label(name)` in `app/ha/catalogue.py`. Use it instead of `slug` for:
  - options in `catalogue.py`;
  - select options, the select parse and climate presets in `controls.py`;
  - enum payloads in `state.py`.

  Keep `slug` only for internal keys, such as the hvac mode map. Change the fault default and option to `No fault`, and the verification options and payload to labels. Strip register codes from entity names. Update the tests that expect slugs. Add tests that:
  - every option, preset and enum payload of both profiles has no underscore and starts with a capital, apart from the fault codes;
  - commands accept labels and reject the old slugs;
  - no entity name matches `\(AIN\d+\)`, `DIN\d` or `OUT\d`.

  Covers P6.1, P6.2, P6.5, P6.8, P6.9. Verify: `make check`.
- [x] 1.2 Update `docs/domain-conventions.md` (labels replace slugs), the `mqtt-controls` K2.2 wording, `docs/design-decisions.md` and the `README.md` power-mode mentions. Verify: `make check`, `npx -y @fission-ai/openspec@latest validate friendly-labels --strict`.
