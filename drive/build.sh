#!/bin/sh
set -eu
cd "$(dirname "$0")"
"${CLANG:-clang}" --target=arm-none-eabi -mcpu=cortex-m4 -mthumb \
  -ffreestanding -fno-builtin -fno-unwind-tables -fno-asynchronous-unwind-tables \
  -Os -Wall -Wextra -Werror -c drive.c -o drive.o
arm-none-eabi-ld -T drive.ld drive.o -o drive.elf
arm-none-eabi-objcopy -O binary drive.elf drive.bin
arm-none-eabi-size drive.elf
if command -v shasum >/dev/null; then shasum -a 256 drive.bin; else sha256sum drive.bin; fi
