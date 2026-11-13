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

and verifies the generated `generated/efw_runtime.c` and
`generated/efw_runtime.h` files.
