# proof_cpp — a theorem prover for C++ functions, placed between ClangIR and LLVM IR

English | [日本語](README.ja.md)

proof_cpp reads C++ functions at the ClangIR (CIR) level and uses an SMT solver
(Z3) to prove that they are free of undefined behaviour and that they satisfy
the contracts written in a separate file. Only when the proof succeeds does it
lower the translation unit to LLVM IR through the same path.

```
C++ source ──clang -fclangir──▶ ClangIR ──[ proof_cpp ]──▶ LLVM IR ──▶ machine code
                                   │             │
                           contracts (.proof)  knowledge of the C++ standard
                           contracts (pre/post) knowledge of the target environment
```

## Why between ClangIR and LLVM IR?

Most of the information needed to reason about undefined behaviour is lost on
the way down to LLVM IR.

| Information | ClangIR | LLVM IR |
|-------------|---------|---------|
| Signedness of integer types | kept as `!cir.int<s, 32>` / `!cir.int<u, 32>` | collapsed into `i32`, indistinguishable |
| That signed overflow is undefined behaviour | `cir.add nsw` | `add nsw` (optimisations may drop it) |
| Integer promotion | explicit as `cir.cast integral` | disappears implicitly |
| Control structures | regions: `cir.if` / `cir.for` / `cir.while` | flattened into basic blocks and branches |
| Names of local variables | `cir.alloca "x"` | numbers such as `%1` |
| Whether a variable is initialised | the `init` attribute of `cir.alloca "x" init` | indistinguishable |
| Short-circuit evaluation | preserved as nested `cir.ternary` | flattened into branches |

At the same time, CIR sits below the AST, so overload resolution and template
instantiation are already done and the semantics are unambiguous. Keeping
structured control flow also pays off: verification conditions can be generated
directly in the style of Hoare logic, instead of computing a fixed point over a
set of basic blocks.

## What is actually proved

When proof_cpp reports success, it has shown that for *every* input satisfying
the preconditions,

- no undefined behaviour occurs inside the function, and
- if the function returns, the postconditions hold (partial correctness).

The set of inputs is not finite, so this is not done by enumeration: inputs stay
symbolic and the resulting formulas are discharged by the solver. Two `int`
parameters span 2^64 combinations, yet proving `midpoint_safe` takes 0.1 s.

One point deserves care: the range of the output is not inferred automatically —
it is checked against what you wrote. Write
`ensures 0 <= result && result <= 100` and that range is proved. Write nothing
and the tool only says that no undefined behaviour occurs. That is the
difference from abstract interpretation, which infers value ranges by itself.

## Verification across function boundaries

Function calls are not inlined; they are replaced by the callee's contract.

- The callee's `requires` becomes a proof obligation at the call site
- The callee's `ensures` may be assumed at the call site

Each function is thus verified independently, while the chain of obligations
guarantees that only values in the valid range flow through the program as a
whole. In `examples/pipeline.cpp`, only `report` — which does not forward the
preconditions of `percentage` — fails.

```
── function report ──
  [counterexample] precondition of the callee
         `percentage` requires `whole > 0` to hold before the call
         counterexample: whole = 0
── function safe_report ──
  → proved: no undefined behaviour, postconditions hold (partial correctness)
```

## Handling external input

Nothing can be assumed about values that come from user input or from a file.
The return value of a function without a body (an external declaration) is
treated as *any* value the type admits: 0 to 255 for `unsigned char`, `INT_MIN`
to `INT_MAX` for `int`.

What gets proved, then, is not a property of the input itself but the fact that
the received value is validated before use. See
`examples/input_validation.cpp`.

```cpp
int apply_checked(int value)        // clamp before passing it on → proved
{
    int percent = read_int();
    if (percent < 0)   { percent = 0; }
    if (percent > 100) { percent = 100; }
    return scale(percent, value);   // scale's precondition 0 <= percent <= 100 is met
}
```

Forget the validation and a counterexample comes back with a concrete input
value.

```
  [counterexample] undefined behaviour: out-of-bounds access
         out-of-bounds access to `a` (4 elements)
         counterexample: return value of read_byte() = 4
```

If you would rather trust an external guarantee than validate, write a contract
on the function that has no body. Such a contract is not verified but assumed,
so the report shows where the trust is placed.

```
Contracts on functions without a body are assumed, not verified (where trust is placed): read_percent
```

The trust boundary therefore collects in one place, which narrows what has to be
audited. Whether you chose to validate the input (`apply_checked`) or to state
the external guarantee as an assumption (`apply_trusted`) is visible both in the
source and in the report.

## Requirements

- A Clang built with ClangIR enabled
- Python 3.10 or later, and Z3

The driver option `-fclangir` has been present since LLVM 21, but CIR generation
is still filling in, so this verifier targets the next release, LLVM 24. It was
tested with `clang version 24.0.0git`. LLVM releases every six months (23.1.0
was released on 2026-08-25), so LLVM 24 is expected in the first half of 2027.
Until then, build the `main` branch.

ClangIR is disabled by default (`CLANG_ENABLE_CIR` is `OFF`), so enable it at
build time. MLIR is pulled in as a dependency and does not have to be listed
among the projects.

```sh
cmake -S llvm -B build -G Ninja \
  -DLLVM_ENABLE_PROJECTS=clang \
  -DCLANG_ENABLE_CIR=ON \
  -DCMAKE_BUILD_TYPE=Release
ninja -C build clang
```

On the Python side:

```sh
python3 -m venv .venv
./.venv/bin/pip install z3-solver
```

Point the tool at the compiler with the environment variable
`PROOF_CPP_CLANG`, or with `--clang`.

```sh
export PROOF_CPP_CLANG=/path/to/llvm/build/bin/clang++
```

Instead of the environment variable you may write it in `.env.local` at the root
of the repository; that file is a local setting and is not committed. With
neither, `clang++` from `PATH` is used.

```sh
echo 'PROOF_CPP_CLANG=/path/to/llvm/build/bin/clang++' > .env.local
```

If the compiler you point at has ClangIR disabled, the tool says so and stops.

## Usage

```sh
./verify examples/midpoint.cpp              # picks up the .proof file of the same name
./verify examples/add.cpp --env             # also print the assumed environment
./verify examples/shift.cpp --std c++20     # choose the language version
./verify examples/undefined_behavior.cpp --all   # also check functions without contracts for UB
./verify foo.cpp --emit-llvm foo.ll         # emit LLVM IR only if the proof succeeds
```

Example run (the real output is in Japanese; translated here):

```
$ ./verify examples/midpoint.cpp
── function midpoint_naive  [_Z14midpoint_naiveii] ────────
  contracts from: specification file
  verification conditions: 2 (proved 0 / refuted 2 / unknown 0)
  [counterexample] undefined behaviour: signed integer overflow
         overflow in signed integer addition (!s32i)
         at: %5 = cir.add nsw %3, %4 : !s32i
         counterexample: hi = 2147483646, lo = 1610612737
  [counterexample] postcondition
         postcondition `result == ( lo + hi ) / 2`
         counterexample: hi = 1610615102, lo = 1610614977
  → not proved

── function midpoint_safe  [_Z13midpoint_safeii] ──────────
  verification conditions: 4 (proved 4 / refuted 0 / unknown 0)
  → proved: no undefined behaviour, postconditions hold (partial correctness)
```

## Writing contracts

### In a separate file (.proof)

Leave the C++ source untouched and put `foo.proof` next to `foo.cpp`.

```
fn sum_to(int n) -> int {
    requires 0 <= n && n <= 1000;

    invariant 0 <= i && i <= n;
    invariant s == i * (i - 1) / 2;

    ensures   result == n * (n - 1) / 2;
}
```

There are five kinds of clause.

| Clause | Meaning |
|--------|---------|
| `requires` | Precondition, assumed on entry |
| `ensures` | Postcondition; the return value is referred to as `result` |
| `invariant` | Loop invariant; with several loops, number them as `invariant 1: ...` |
| `assume` | An assumption about the environment: assumed, never proved |
| `unroll` | How many times to unroll a loop, instead of giving an invariant |

Integers in these expressions are read as mathematical integers that do not
overflow. Writing `a + b <= INT_MAX` therefore means "the (non-overflowing) sum
of a and b fits in an int". The available constants (`INT_MAX`, `SIZE_MAX`,
`CHAR_BIT` and so on) are derived from the target environment. `abs`, `min` and
`max` are available. In loop invariants you may refer to the local variables
visible at that point by name, because ClangIR keeps them as `cir.alloca "i"`.

### In the C++ source (pre / post)

Clang does not implement the C++26 contracts proposal, P2900R14 ("No" in
`clang/www/cxx_status.html`). As a stand-in, `include/proof_cpp_contract.h`
expands `pre` / `post`, written the same way, into `annotate` attributes. The
contracts survive into ClangIR as `#cir.annotation<"pre:...">`, where the
verifier reads them.

```cpp
int average(int a, int b)
    pre(a >= 0) pre(b >= 0)
    post(r: r == (a + b) / 2)
{
    return a / 2 + b / 2 + (a % 2 + b % 2) / 2;
}
```

The result binding of `post(r: ...)` is written just as in P2900. Once Clang
implements contracts, the `#if` in that header can be switched over to the
language feature so that the contracts themselves — rather than annotations —
are read from ClangIR. Note that `contract_assert` inside a function body cannot
be expressed as an annotation and is therefore not supported.

A specification file and in-source contracts can be used together; the clauses
from both are combined.

## What the prover knows

### Target environment

Read from the attributes of the ClangIR module. Clang records the ABI of the
compilation target as `cir.int_type_width`, `cir.size_type_width`, `cir.triple`
and `dlti.dl_spec`, so the verifier can adopt them as axioms as they are. Use
`--env` to see them.

```
target triple      : arm64-apple-macosx26.0.0
width of int       : 32 bit
width of size_t    : 64 bit
width of pointers  : 64 bit
endianness         : little
```

### The C++ standard

Depending on `--std`, the prover switches which operations are undefined
behaviour under which conditions (`LanguageModel` in `cirproof/target.py`).

| Subject | Rule |
|---------|------|
| Signed integer overflow | Undefined behaviour (detected via the `nsw` flag of `cir.add` and friends) |
| Unsigned integer wraparound | Defined behaviour, modulo 2^N |
| Division or remainder by zero | Undefined behaviour |
| `INT_MIN / -1` | Undefined behaviour |
| Shift amount at or beyond the width of the type, or negative | Undefined behaviour |
| Left shift of a negative value | Undefined behaviour up to C++17; defined behaviour from C++20 (P0907R4) |
| Overflow of a signed left shift | Undefined behaviour up to C++17; modulo 2^N from C++20 |
| Reading an indeterminate value | Undefined behaviour up to C++23; erroneous behaviour in C++26 (P2795R5) |
| Out-of-bounds array access | Undefined behaviour |
| Integer promotion | Explicit as `cir.cast integral`, so the prover sees that the arithmetic happens in the promoted type |

Differences between language versions do show up in the results.
`examples/shift.cpp` produces two counterexamples under C++17 — the left shift
of a negative value and its overflow — but is proved under C++20.

## The examples

| Example | Subject | Result |
|---------|---------|--------|
| `add.cpp` | Integer addition | Proved with preconditions; without them, a counterexample for overflow |
| `abs.cpp` | Absolute value | Shows that `x > INT_MIN` is required |
| `max2.cpp` | Maximum of two values | Proves a postcondition containing a conditional operator |
| `divide.cpp` | Integer division | Shows that both division by zero and `INT_MIN / -1` must be excluded |
| `add_short.cpp` | Adding two `short`s | Proved without preconditions, thanks to integer promotion |
| `midpoint.cpp` | Midpoint in a binary search | The naive version is refuted; `lo + (hi - lo) / 2` is proved |
| `sum_to.cpp` | A summation loop | Proves the postcondition from a loop invariant |
| `at.cpp` | Array subscripting | Checks out-of-bounds access and reads of indeterminate values |
| `shift.cpp` | Left shift | The result depends on the language version |
| `contract_in_source.cpp` | In-source contracts | `pre` / `post` read through ClangIR |
| `pipeline.cpp` | Verification across functions | The caller that fails to forward preconditions is refuted |
| `input_validation.cpp` | External input | Points out missing validation and makes the trust boundary explicit |
| `undefined_behavior.cpp` | No contracts | Checks undefined behaviour only, and reports counterexamples |

Regression tests:

```sh
./.venv/bin/python -m tests.test_examples
```

## Meaning and limits of the verification

A successful proof means that, for every input satisfying the preconditions,

- no undefined behaviour occurs inside the function, and
- if the function returns, the postconditions hold (partial correctness).

Termination is not proved. If a loop is unrolled with `unroll` instead of being
given an invariant, only that many iterations have been examined, and the report
says so.

Calls are replaced by contracts, so the correctness of a callee has to be
established by verifying that function itself. When a function without a
contract is called, its return value is treated as an arbitrary value and the
report notes it.

Not supported at present:

- Calls to functions taking pointer parameters (the callee could write through them)
- Floating point
- Classes, writes through references, dynamic allocation, exceptions
- Termination (partial correctness only)
- The size of the object a pointer parameter points to (treated as storage of
  unknown size, with no bounds checking)
- `contract_assert` (it cannot be expressed as an annotation)

On encountering one of these, the tool prints `[unsupported]` and abandons that
function, rather than wrongly reporting success.

## Structure of the implementation

| File | Role |
|------|------|
| `cirproof/parse.py` | Reads the textual form of ClangIR: builds a tree from nested regions and picks up the contracts in `#cir.annotation` |
| `cirproof/cirtypes.py` | CIR types, keeping signedness and bit width |
| `cirproof/target.py` | Knowledge of the target environment and of the C++ standard |
| `cirproof/spec.py` | Parsing of specification files and in-source contracts |
| `cirproof/symexec.py` | Symbolic execution and generation of verification conditions |
| `cirproof/driver.py` | Invoking Clang, discharging conditions with Z3, reporting |

### How verification conditions are built

The body of a function is executed symbolically, path by path, collecting the
conditions that must hold. For each condition the solver is asked whether
`path condition ∧ ¬condition` is satisfiable; if it is, the model is shown as a
counterexample.

When a loop has an invariant, it is not unrolled. Instead the proof splits into
three parts.

1. The invariant holds when the loop is first reached
2. From an arbitrary state satisfying the invariant and the loop condition, one
   iteration re-establishes the invariant
3. The state after the loop follows from the invariant and the negation of the
   loop condition

For step 2 the storage written by the loop body is replaced by unknown values.
If the target of a write cannot be determined, verification is abandoned rather
than producing an unsound proof.

### How specification expressions are treated

Expressions in specifications should read as integers that do not overflow, so
CIR values are sign-extended into sufficiently wide bit vectors and evaluated
with bit-vector arithmetic. Using mathematical integers (Z3's `Int`) makes the
formulas unsolvable once bit operations are mixed in, hence the choice to keep
everything in one theory.

Solvers cannot handle division on wide bit vectors, so when the divisor is
symbolic the operands are first narrowed to the width of the target type. That
the narrowing is valid — that the values fit in that width — is itself added as
a proof obligation, so soundness is preserved. When the divisor is a constant
no narrowing happens, which keeps expressions such as `(a + b) / 2` usable as
written.

## License

MIT License. See [LICENSE](LICENSE).
