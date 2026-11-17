# C Parser Decision

## Current Decision

EFW Studio now uses a small `pycparser` AST adapter in
`efw_studio/c_parser.py` for source indexing.

- Function declarations and definitions keep the existing `functions[]` response shape.
- Named `struct` and `union` declarations are exposed as additive `types[]` metadata.
- A registered `first_record_pointer` context is excluded from data ports; `ctx->field` accesses are exposed with read/write mode for the property panel.
- Files using unsupported compiler extensions fall back to the existing signature scanner.
- The parser never infers whether a field means `kp`, `period_ms`, a sensor reading, or another EFW property.

This is deliberately an indexing layer, not a C compiler and not a replacement for the component registry.

## Why Not Copy `lession`

`/home/aaa/lession` is a strong reference implementation for browser-side C teaching:

- `tree-sitter-c` provides the syntax tree.
- Its custom AST has useful function and record type information.
- Its linker handles small multi-file teaching projects.
- It reports struct layout and enum information for its x86-64 teaching ABI.

It is not a drop-in EFW backend:

- Its parser and evaluator target a bounded teaching subset, not arbitrary embedded C builds.
- Its preprocessing model is browser-native and does not consume a project's compiler command line.
- Its type layout intentionally assumes a teaching x86-64 ABI.
- No root `LICENSE` file was found in the inspected project, so its implementation should not be copied into EFW without license verification.

## Alternatives

| Option | Role | Decision |
| --- | --- | --- |
| `pycparser` | Lightweight Python-side source index | Use now for declarations and record fields |
| `tree-sitter-c` | Fast editor outline and syntax recovery | Consider later for UI-only editing support |
| Clang/libclang | Target-aware authoritative semantic analysis | Add later when compile commands and toolchain packaging are defined |
| GCC dumps | Build/compiler diagnostics | Keep for build validation, not as the metadata API |

Clang is not installed in the current environment. It should become the authoritative backend only after EFW has a target configuration containing include paths, defines, language mode, compiler flags, and ABI/target information.

## Property Boundary

Automatically safe source facts:

- Function name, return type, parameter names and types.
- Named record fields and their source locations.
- Mappable scalar types such as `f32` and `i32`.
- Context field access and source line, without inferring its business meaning.

`@efw.function` and `@efw.property` comments are the source metadata contract. A property declares its type and constraints, while its current value is read from the unique simple assignment in the annotated function body.

Only a function with `@efw.function` is exposed in Studio's function-binding selector and eligible for generated calls. Unannotated functions remain available for source navigation and diagnostics, but cannot be bound through a component.

Studio property edits replace that source literal under a file revision check. The value is not copied into `efw.json` and the generator does not inject a second runtime parameter path.

Semantic component properties require an explicit source or model contract:

- PID gains and limits.
- Sensor units, scale, and sampling period.
- Event topic and payload meaning.
- Whether a record is a configuration object, a message, or runtime state.

The parser rejects missing or ambiguous property assignments; field-name heuristics should not silently create properties or change generated behavior.

## Persistent Index

The parser output is cached under `.efw/index/`, not in `efw.json`. The cache is keyed by source file size/mtime and content fingerprint, parser version, and scan configuration. `project.open` may return cached symbols while a background worker refreshes changed files; `blueprint.check` and v2 generation require a fresh index before validating or emitting code.

Example:

```c
/* @efw.function type=actuator.custom label="调速"
 * @efw.property name=base_speed type=i32 min=0 max=3000 step=1
 */
void Tune(void)
{
    int32_t base_speed = 1800;
}
```
