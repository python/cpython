The tier-2 optimizer now removes specialized ``POP_TOP`` operations when
it can prove that the discarded integer, float, or Unicode value is immortal.
This avoids emitting the corresponding reference-close sequence in JIT code.
