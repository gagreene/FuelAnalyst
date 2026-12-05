# Test data

Store small, deterministic inputs and golden outputs here. Organize fixtures by
component or workflow, and document how any golden output was generated.

Do not store generated test runs here; write those to `tests/results` or use
pytest's `tmp_path` fixture.

## fofem694/

- `burnup_parameters_694.brn`: golden output. The 113-switch Burnup parameter file that the official
  FOFEM 6.9.4 `runfofem.exe` accepted in the manual smoke tests (`tests/manual/`). It is what
  `fofem_gui_emissions._write_burnup_params_694()` writes for `intensity=500`, `ig_time=60`,
  `windspeed=2`, `depth=0.3`, and `ambient_temp=20`, apart from line endings (the writer emits CRLF), and
  `tests/unit/test_fofem_gui_emissions.py` checks that. Regenerate it by calling that function with those
  values, then confirm `runfofem.exe` still accepts it with the smoke scripts.
- `FFI_FOFEM_Sample.tre`: an input, not a golden output. A FOFEM tree-mortality file in the FFI export
  layout (plot DylanCkRx03; CRNSCH, BOLCHR, and CRCABE rows) used by the optional mortality step of the
  manual smoke scripts. Its upstream source was not recorded when it was added (commit 74010d8).
