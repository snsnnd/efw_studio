# STM32 Import Demo

This is a small CubeMX/Keil-shaped project used by the automated import test.
It contains:

- `stm32_import_demo.ioc`: CubeMX metadata.
- `MDK-ARM/stm32_import_demo.uvprojx`: Keil source and include paths.
- `Core/`: generated application files.
- `bsp/`: user functions that can be bound to EFW components.
- `Drivers/`: a vendor source file that is visible but excluded from function binding.

The test copies this directory to a temporary location, imports it, binds:

```text
task.tick -> read_temperature -> scale_temperature -> write_temperature
```

and verifies the v2 artifacts `generated/efw_app.c`, `generated/efw_slots.c`,
`generated/efw_generated.h` and `generated/efw_slots.h`.

This is an **import fixture**, not a buildable Keil project: its uvprojx has no
startup file, linker options, or `uAC6`/compiler metadata. It is not valid target
build or HIL evidence.
