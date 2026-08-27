# Change Log

## 1.2.1

- Use the toolchain selected in the official IAR Build extension.
- Keep `iarAutoConfig.iarPath` as a fallback when no IAR toolchain is selected.
- Detect arbitrary `.eww` filenames from their project references instead of assuming `Project.eww`.
- Do not emit a nonexistent workspace when a project has no `.eww` file.

## 1.2.0

- Added a multi-select dialog for build configurations and generated actions.
- Added STM32F1 and STM32F0 support.
- Added build, flash without debugging, and attach configurations.
- Added integration with the IAR Build project view.
- Added automatic project discovery and first-open generation.
