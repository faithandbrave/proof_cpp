# proof_cpp — a theorem prover for C++ functions, placed between ClangIR and LLVM IR

English | [日本語](README.ja.md)

proof_cpp reads C++ functions at the ClangIR (CIR) level and uses an SMT solver (Z3) to prove that they are free of undefined behaviour and that they satisfy the contracts written in a separate file. Only when the proof succeeds does it lower the translation unit to LLVM IR through the same path. The notation for contracts follows Rattle and AnTT, the proof assistant its contracts are written in.

```
C++ source ──clang -fclangir──▶ ClangIR ──[ proof_cpp ]──▶ LLVM IR ──▶ machine code
                                   │             │
                           contracts (.proof)  knowledge of the C++ standard
                           contracts (pre/post) knowledge of the target environment
```

**The verifier's own output is in Japanese.** Every run it shows here is translated; there is no English
mode to pass. What a contract is written in is a separate matter: the notation takes both AnTT spellings
and ASCII ones.

## What it buys you

A test picks inputs and runs them. This verifier keeps inputs symbolic, so a function of two `int`s faces all 2^64 combinations at once -- proving `midpoint_safe` takes 0.3 s. A sanitizer sees the path that ran; this sees every path, without running any.

| Means | What it sees | What comes out |
|---|---|---|
| Tests | The paths the chosen inputs took | The input that failed |
| Sanitizers (UBSan / ASan) | The path that ran | The violation where it was hit |
| Static analysis | Every path, approximated | Warnings, false positives among them |
| proof_cpp | Every path, symbolically | A counterexample (a concrete input), or a proof |

Nothing is approximated, so what comes back is a counterexample or a proof rather than a warning. A counterexample names the inputs and the line, so it reproduces as it stands.

```
── 関数 midpoint_naive  [_Z14midpoint_naiveii] ────────────
  契約の出どころ: 仕様ファイル、本体から読み取った効果
  検証条件: 2 件（証明 0 / 反例 2 / 不明 0）
  [反例] 未定義動作: 符号付き整数のオーバーフロー
         符号付き整数の加算によるオーバーフロー（!s32i）
         該当: examples/01-integer/midpoint.cpp:5:13
                   return (lo + hi) / 2;
                           ^
         反例: hi = 2147483646, lo = 1073741829
```

Contracts live outside the source, in a `.proof` file, so nothing in existing code has to change to begin. Without a contract the undefined-behaviour checks still apply. LLVM IR is emitted only when the proof goes through, which is what makes this fit into a build ([Wiring it into a build](#wiring-it-into-a-build)).

Leaving the language alone is the other reason for this position in the pipeline. Rather than constraining the language the way Rust or Rattle does, it takes the C++ that is already written.

## Contents

- [What it buys you](#what-it-buys-you) -- against tests, sanitizers and static analysis
- [What is actually proved](#what-is-actually-proved) -- what a proof here claims
- [How this differs from a proof assistant (Lean and the like)](#how-this-differs-from-a-proof-assistant-lean-and-the-like) -- automation against expressive power
- [Requirements](#requirements) / [Usage](#usage)
- [Why between ClangIR and LLVM IR?](#why-between-clangir-and-llvm-ir) -- the reason for this position

What can be proved:

- [Catching undefined behaviour](#catching-undefined-behaviour) -- lifetime, bounds, type punning, storage, iterators, NaN, uninitialised members
- [Proving across function boundaries](#proving-across-function-boundaries) -- separate declaration and definition, inherited contracts, external input
- [Control flow and termination](#control-flow-and-termination) -- loops, recursion, `goto`
- [Resources and concurrency](#resources-and-concurrency) -- destructors, mutexes, deadlock
- [Keeping exceptions inside the function](#keeping-exceptions-inside-the-function)
- [How the C++ standard library is treated](#how-the-c-standard-library-is-treated)

Writing and contents:

- [Writing contracts](#writing-contracts) -- the notation
- [What the prover knows](#what-the-prover-knows) -- the language and the target
- [The examples](#the-examples) -- 89 categories, 147 translation units
- [Meaning and limits of the verification](#meaning-and-limits-of-the-verification)
- [FAQ](#faq) -- SMT and theorem proving, second-order logic, sanitizers and static analysis
- [Future work](#future-work-proving-the-template-itself-a-separate-repository) -- a design for proving the template itself

## What is actually proved

When proof_cpp reports success, it has shown that for *every* input satisfying the preconditions,

- no undefined behaviour occurs inside the function, and
- if the function returns, the postconditions hold (partial correctness).

The set of inputs is not finite, so this is not done by enumeration: inputs stay symbolic and the resulting formulas are discharged by the solver. Two `int` parameters span 2^64 combinations, yet proving `midpoint_safe` takes 0.3 s here, clang's own start-up included.

One point deserves care: the range of the output is not inferred automatically — it is checked against what you wrote. Write `ensures 0 <= result && result <= 100` and that range is proved. Write nothing and the tool only says that no undefined behaviour occurs. That is the difference from abstract interpretation, which infers value ranges by itself.

## How this differs from a proof assistant (Lean and the like)

This verifier and a proof assistant such as Lean sit at opposite ends of the trade-off between automation and expressive power. Neither replaces the other, so the differences are set out here. This section is rewritten whenever the expressive power grows.

| | proof_cpp | Lean and other proof assistants |
|---|---|---|
| Logic | First order: a decidable fragment (bit-vectors, arrays, IEEE 754) plus uninterpreted functions and limited quantifiers | Dependent type theory; higher order and inductive definitions alike |
| How a proof is made | Verification conditions are generated and handed to an SMT solver; a person writes contracts, and lemmas where needed | A person builds it with tactics; automation assists |
| Induction | Over an index only, split into a base case and a step for the solver | Over any inductive definition |
| What the proof leaves behind | SMT-LIB2 per verification condition, plus a manifest; another solver can redo them (`--emit-proof` / `--recheck`). It carries the hashes of the source and the contracts, how the source was compiled, the versions of the tool and its rules, which checks were relaxed and which functions were never looked at, so what was proved and under what conditions can be read off the artifact | A proof term, recheckable by a small kernel |
| What rechecking establishes | That the solver's answer was right; not that the query was the right one | That the proof follows the rules of the system |
| What is verified | The ClangIR the compiler actually emits | A function written in that system, or a model built by hand |
| What failure looks like | A counterexample, or "unknown" | The proof does not finish; the person stops |
| Effort per function | A few lines of contract; total correctness of a binary search in five clauses and 0.4 s | Hours to days of hand-written proof |

### Where the expressive power ends

What can and cannot be stated is decided by one question: what can be quantified over. Here, that is **integers** -- and, through them, the **subscripts** of a contiguous region.

| Quantified over | Can it be stated | Example |
|-----------------|------------------|---------|
| Integers | Yes | `∀ j. 0 ≤ j × j < n → a[j] ≡ 0`, `lemma … (n : int)` |
| Elements of a contiguous region | Yes, by way of the subscript | `∀ j. … → a[j] ≤ a[j + 1]` |
| Storage (a pointer itself) | No | "for any array whatsoever". A predicate expanded at a use site says it of that site only |
| A recursive data structure | No | The length of a linked list, the height of a binary tree |
| Functions and predicates | No | "an operation preserving a predicate P", which takes a predicate as an argument |
| Types | No | "for any T". A template is handled one instantiation at a time |
| Real numbers | No | A bound on the rounding error; floating point is the bits of IEEE 754 |

Because integers are all that can be quantified over, invariants **can** be named and built upon (`predicate` / `ghost fn` / `lemma`), while induction **over a structure** cannot be done. A predicate such as `sorted a n` is expressible; "the result is a permutation of the input" is not, as a permutation quantifies over a correspondence (a bijection) between elements.

The other limit is not what can be quantified over but what the solver can settle.

- Non-linear bit-vector arithmetic (a product such as `n * (n + 1)`) is within reach when the range is bounded and nearly hopeless when it is not. Reading lemmas and axioms as mathematical integers is how that wall is avoided
- A formula mixing program values (bit-vectors) with mathematical integers is heavy going for the solver. They mix where a specification-only function is applied to a program value
- With a quantified premise around, satisfiability -- whether a path is reachable -- is almost never settled. When it is not, the path is taken to be reachable and a note says so

### How far dependent types reach

The largest single difference from Lean is whether the logic is a dependent type theory. This does not divide into can and cannot, so it is set out in three parts.

**As refinement types, they can be written.** `{ n : int | 0 ≤ n }`, or an array of length `n`: dependence on a value carried as a predicate. `proof::ranged<T, Lo, Hi>` and `proof::fin<N>` in [`include/proof/dependent.hpp`](include/proof/dependent.hpp) are exactly this, and the verifier knows that library (see [Value-dependent types](#value-dependent-types-proofranged--prooffin)). Dafny, F\*, Liquid Haskell and Frama-C all do this with an SMT solver. A dependent pair (a Σ type) can be written too, as a struct with an invariant (`proof::sized<T>`), and a dependent function (a Π type) is just a contract that mentions the value of an argument.

**Dependent types in full do not close automatically.** Once type-level computation, theorems over inductive data types, or deciding when two types are equal come into it, type checking needs a proof of an arbitrary proposition. That is outside the decidable fragment, and does not come down to anything an SMT solver can be handed. It is why a person writes proof terms in Lean or Agda.

**C++ constrains this as well.** A C++ type cannot depend on a runtime value: only constants may be template arguments, so a type carrying its length, as `Vec n` does, cannot be given to the C++ code and never appears in ClangIR. Dependent types can live only on the specification side; a length fixed at run time has to be carried as a value, the way `proof::sized<T>` does.

### Impossible in principle, versus not implemented

[Meaning and limits of the verification](#meaning-and-limits-of-the-verification) sets these out in three groups.

- **Impossible in principle** (undecidability around termination, liveness, whether the specification says what was meant). Changing method does not remove these
- **Needs a different model** (memory ordering, thread interleaving, priority inversion, a template as opposed to an instantiation). Outside this design, but a different design reaches them
- **Not in ClangIR** (the range of values of an unscoped enum with no fixed underlying type). Looking only at ClangIR cannot tell, but the same compiler yields it by another route
- **Merely unimplemented** (`contract_assert` is all that is left; it goes in once Clang implements P2900)

The third kind follows from this design taking ClangIR as its input. An unscoped enum with no fixed underlying type has a range of values fixed by its enumerators, and putting a value outside it in is undefined ([expr.static.cast]/10). In ClangIR the enum has already been lowered to that underlying type, and `static_cast<Small>(i)` appears as nothing more than `cir.cast integral %2 : !s32i -> !u32i`. Not even the enum's name occurs anywhere in the CIR, so the range check cannot be written there.

That turned out not to mean "no amount of work on the verifier recovers it". Running the same compiler again under `-fsyntax-only -Xclang -ast-dump=json` yields both the enumerators' values and the position of each conversion, and matching those against the position a ClangIR operation carries fixes which conversion has to fall in which range. That is implemented as [`cirproof/astinfo.py`](cirproof/astinfo.py) ([the range of values of an enumeration](examples/51-enum/)). Where a position is not matched no check is added, so a miss falls on the side of staying quiet, as before.

So what belongs in this kind is decided by whether stepping outside ClangIR recovers it. If it does, the gap is one of implementation; if it does not, it is a real limit. Nothing is left here at present.

The limit of expressive power belongs to the second group. Widening what can be quantified over means leaving this decidable fragment, and at that moment the work moves to the side where a person writes the proof. How far the automatic side can be pushed is the question this design asks.

### What a proof assistant can do and this verifier cannot

- **Induction over a structure.** Induction over an index is available through `lemma … by induction`; induction over the structure of a list or a tree is not
- **Higher-order properties:** a predicate taking a predicate, or quantification over functions as values
- **Real numbers and analysis.** Floating point is treated as the bits of IEEE 754, so an analytic property such as a bound on the rounding error cannot be proved
- **Refinement of an abstract data type.** There is no way to state that a C++ implementation corresponds to an operation on a mathematical set (a model field), which keeps the postconditions of code using the standard library to claims about concrete values
- **Trust in the system itself.** A proof assistant rechecks its proof terms in a kernel, so what has to be trusted is tiny; here the SMT solver's answer is believed (see below)

### What this verifier can do and a proof assistant cannot (not as it stands)

- **It already knows what C++ means:** integer promotion, signed overflow, the ban on overlap in `memcpy`, the preconditions of the standard library. Doing the same in a proof assistant starts with formalising the semantics of C++
- **What is verified is the compilation itself.** Not a model, but the ClangIR on its way down to LLVM IR, which leaves the gap between model and code nowhere above the level of ClangIR
- **Nobody writes a proof.** Contracts alone are enough, and it runs as one stage of the build. Whether a tool can be added to an existing codebase is decided by this difference
- **Properties peculiar to programs are picked up mechanically:** a cycle in lock acquisition order, a forgotten release, an invalidated iterator, an expired lifetime, a local handed to a thread

### The difference in what has to be trusted

A proof assistant trusts its kernel. This verifier trusts the SMT solver, ClangIR, the description of the target environment, the table of standard library contracts, and itself -- some fifteen thousand lines of Python. That last one is demonstrably the weak point: twelve holes that let a false proof through turned up while trying it out (a symbol recreated after being discarded, a precondition checked in the state after the call, `old` read at the wrong point, a callee's writes before it threw, and three cases of state added without being dropped). The axioms of a `ghost fn` and anything written with `proof_assume` are premises too, not obligations; the axioms are checked for contradiction and the report lists which ones were assumed.

The first of those five can be dropped, with [the proof artifact](#leaving-the-proof-behind): once the queries are written out, another solver can redo them. The remaining four cannot. The verifier itself in particular has nothing answering to the small kernel that rechecks a proof term, and that is where the difference in trust from a proof assistant lies.

## Requirements

- A Clang built with ClangIR enabled
- Python 3.10 or later, and Z3

The driver option `-fclangir` has been present since LLVM 21, but CIR generation is still filling in, so this verifier targets the next release, LLVM 24. It was tested with `clang version 24.0.0git`. LLVM releases every six months (23.1.0 was released on 2026-08-25), so LLVM 24 is expected in the first half of 2027. Until then, build the `main` branch.

ClangIR is disabled by default (`CLANG_ENABLE_CIR` is `OFF`), so enable it at build time. MLIR is pulled in as a dependency and does not have to be listed among the projects.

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

Point the tool at the compiler with the environment variable `PROOF_CPP_CLANG`, or with `--clang`.

```sh
export PROOF_CPP_CLANG=/path/to/llvm/build/bin/clang++
```

Instead of the environment variable you may write it in `.env.local` at the root of the repository; that file is a local setting and is not committed. With neither, `clang++` from `PATH` is used.

```sh
echo 'PROOF_CPP_CLANG=/path/to/llvm/build/bin/clang++' > .env.local
```

If the compiler you point at has ClangIR disabled, the tool says so and stops.

## Usage

### Installing

```sh
git clone https://github.com/faithandbrave/proof_cpp.git
cd proof_cpp
python3 -m venv .venv
.venv/bin/pip install -e .          # .[dev] to run the lint as well
```

Point it at a clang built with ClangIR through `PROOF_CPP_CLANG` or `--clang`.

```sh
export PROOF_CPP_CLANG=/path/to/clang++
```

### Trying it

The proof does not go in the C++ source. Write it in a separate `.proof` file of the same name as the source, in the same directory.

```cpp
// midpoint.cpp
int midpoint_naive(int lo, int hi) { return (lo + hi) / 2; }
int midpoint_safe(int lo, int hi) { return lo + (hi - lo) / 2; }
```

```
-- midpoint.proof
fn midpoint_naive (lo : int) (hi : int) -> int {
    requires { 0 ≤ lo × lo ≤ hi }
    ensures  { lo ≤ result × result ≤ hi }
}

fn midpoint_safe (lo : int) (hi : int) -> int {
    requires { 0 ≤ lo × lo ≤ hi }
    ensures  { lo ≤ result × result ≤ hi }
}
```

```sh
./verify midpoint.cpp
```

The naive one overflows at `lo + hi` and is refuted; `lo + (hi - lo) / 2` is proved. Every symbol has an ASCII spelling (`<=` for `≤`, `&&` for `×`, `==` for `≡`).

### Wiring it into a build

[`examples/cmake-project/`](examples/cmake-project/) runs the proofs as part of a CMake build. Configure it with `cmake -S examples/cmake-project -B build -DPROOF_CPP_ROOT=<this repository>` and the proofs run on every build. Copy [`cmake/ProofCpp.cmake`](examples/cmake-project/cmake/ProofCpp.cmake) into a project and attach it to the targets to be verified.

```cmake
list(APPEND CMAKE_MODULE_PATH ${CMAKE_CURRENT_SOURCE_DIR}/cmake)
include(ProofCpp)

add_library(geometry src/clamp.cpp src/buffer.cpp)
target_include_directories(geometry PUBLIC include)

proof_cpp_verify(geometry
    SOURCES
        ${CMAKE_CURRENT_SOURCE_DIR}/src/clamp.cpp
        ${CMAKE_CURRENT_SOURCE_DIR}/src/buffer.cpp)
```

A function that fails its contract stops the build, so unproved code does not reach the artifact. A `.proof` of the same name is a dependency too, so editing a contract re-runs the verification. List a header that carries contracts under `HEADERS`: CMake cannot know what the verification command includes, so editing a header left off that list does not re-run the proof. When a callee's contract lives in another translation unit, list its `.proof` under `SPECS`; without it the call passes as an external function and its precondition never becomes an obligation.

```cmake
proof_cpp_verify(app ALL
    SOURCES ${CMAKE_CURRENT_SOURCE_DIR}/src/main.cpp
    HEADERS ${CMAKE_CURRENT_SOURCE_DIR}/include/geometry.h
    SPECS   ${CMAKE_CURRENT_SOURCE_DIR}/src/clamp.proof)
```

Contracts written in the sources need `proof_cpp_contract.h` in the project's own build as well. The verifier force-includes it when verifying, but an ordinary compiler needs the include path, or the contracts are syntax errors. `ProofCpp.cmake` defines a `proof_cpp::contract` target for that.

```cmake
target_link_libraries(geometry PUBLIC proof_cpp::contract)
```

### Running it

```sh
./verify examples/01-integer/midpoint.cpp              # picks up the .proof file of the same name
./verify examples/01-integer/add.cpp --env             # also print the assumed environment
./verify examples/01-integer/shift.cpp --std c++20     # choose the language version
./verify examples/01-integer/undefined_behavior.cpp --all   # also check functions without contracts for UB (the standard library's own internals are left out)
./verify foo.cpp -X=-Iinclude               # pass an argument to the compiler (for proof_assert)
./verify foo.cpp --only f --only g          # restrict to certain functions
./verify foo.cpp --unroll 16                # unroll a loop instead of giving an invariant
./verify foo.cpp --alias-limit 7            # how many pointer parameters to examine for aliasing
./verify foo.cpp --emit-llvm foo.ll         # emit LLVM IR only if the proof succeeds
./verify foo.cpp --instantiate 'Ring<int, 4>'  # instantiate a template, then verify it
./verify foo.cpp --emit-proof proof/        # write the proof artifact out as SMT-LIB2
./verify --recheck proof/                   # solve the written proof again, on its own
```

Four more make a real project easier to approach.

```sh
# take the include paths, macros and language version from compile_commands.json
./verify src/foo.cpp --compile-db build

# when a callee's contract lives in another translation unit, list its .proof
./verify src/main.cpp -s src/clamp.proof -s src/buffer.proof

# machine-readable output for a CI: which condition failed, where, and with what;
# also what was relaxed, what was assumed, the target, and what was not verified
./verify src/foo.cpp --json proof.json --fail-on refuted

# starting on an existing codebase: record what is unproved, then fail only on what is new
./verify src/foo.cpp --all --write-baseline proof.baseline
./verify src/foo.cpp --all --baseline proof.baseline
```

A baseline silences only what matches on all three of the function's mangled name, the kind of check and the message. An unproved obligation of the same kind, raised in another function, stays a failure. Since the mechanism exists to silence failures, matching too widely would swallow new ones; the example tests check that dropping one line from the baseline brings that failure back.

### Leaving the proof behind

By default a successful proof leaves nothing but the report: the solver said "unsatisfiable", and that has to be taken on faith. With `--emit-proof` the queries handed to the solver are written out.

```sh
./verify examples/01-integer/add.cpp --emit-proof proof/
```

Each verification condition becomes one `.smt2` file, alongside a `manifest.json` that ties them together. The `.smt2` is plain SMT-LIB2, so it can be solved without going through this verifier at all.

```sh
$ z3 proof/add-signed-overflow-0001.smt2
unsat
```

That `unsat` is the proof of this one condition: no values satisfy `path condition ∧ ¬(the condition that must hold)`, which is to say the condition holds on every path. The head of the file carries, as comments, which check of which function it is, where in the source it sits, and which axioms were assumed.

`--recheck` reads nothing but that directory and solves every file again.

```sh
$ ./verify --recheck proof/
Rechecking the proof artifact: proof
  solver that wrote it: z3 5.5.0
  solver now: z3 5.5.0
  the source examples/01-integer/add.cpp is unchanged since the proof was written

  Verification conditions: 2 (agreed 2 / disagreed 0)
  → every written proof was solved again
```

This path touches neither ClangIR nor the symbolic execution. A file whose contents no longer match the hash in the manifest is reported as a disagreement, so a rewritten query cannot pass, and the hash of the source is kept as well, so a proof written before an edit cannot pass as a proof of the code after it. The manifest lists the functions of the translation unit that were not verified: an artifact from verifying one function with `--only` should not read as "this file is verified".

The manifest records the extra arguments given to clang (`-I`, `-D`): different arguments compile different code from the same source.

The manifest records the hash of the contract files as well. What was proved is that *this* code meets *this* contract, so without the contract "verified" has no content -- an empty contract passes anything. A re-solve says so when a contract has changed.

The manifest also records which version of the tool wrote it and how many language rules were in force. A different version may encode different rules, so re-solving the same queries does not mean they were built from the same rules.

The answer recorded in the manifest is not covered by a hash, so it is checked another way. A `status` and the `expect` of the same entry that cannot both hold mean one of them was rewritten -- turning a `refuted` into a `proved` is enough to make the report read "all re-solved". Entries can also be removed altogether, so a query that is present while nothing in the manifest points at it is reported too. An entry can also be pointed at another query -- an easy one in place of a hard obligation -- which is caught by matching the function and mangled name written in the query's own header against the entry. What was assumed is matched the same way: the query itself still carries its assumptions, so the proof stays sound, but dropping them from the manifest would misstate what it rests on. Refuted conditions are written out too, recorded as expecting `sat` -- a counterexample exists -- so that a counterexample quietly disappearing is also reported as a disagreement.

Writing out and re-solving all 147 translation units of the examples across the 89 categories re-solved every one of the 51 kinds of verification condition. The example tests round-trip five of them, chosen to differ in kind, on every run, and the whole sweep is run with [`tools/roundtrip.py`](tools/roundtrip.py), which takes each example's standard version and extra arguments from the regression table so that nothing is missed.

Passing `--emit-proof` together with `--emit-llvm` marks the functions in the LLVM IR that was written out. The LLVM IR written out carries the source's absolute path at its head (`ModuleID` and `source_filename`): that is what clang does under `-fclangir`, which without it leaves a relative path. Shipping the IR means rewriting that yourself. The record of what was relaxed does not carry a baseline's path.

```llvm
define noundef i32 @_Z3addii(i32 noundef %0, i32 noundef %1) #0 !proof_cpp.verified !2 {
...
!proof_cpp.verified = !{!2}
!2 = !{!"proof_cpp", !"_Z3addii", i64 2, !"a5efdfc2...(the hash of the manifest)"}
```

Only functions whose every verification condition went through are marked, so that a later tool can tell which functions were verified and which artifact backs them. Since a mark that leaves the output unreadable as LLVM IR would defeat the purpose, the example tests take it as far as assembling the result.

What the artifact removes is one thing only: **having to believe the solver's answer**. Whether the symbolic execution models C++ faithfully is not something it can settle; if the query is wrong, all that can be confirmed is that the wrong query is unsatisfiable.

`./verify --list-kinds` prints the names a check goes by, so that `--ignore-kind signed-overflow` can leave out one that is not wanted yet. The IR can still be written with one switched off, but it is announced -- "passed verification apart from what was relaxed (...)" -- and what was relaxed is recorded in the `!proof_cpp.verified` metadata. Three options relax in the same way: `--ignore-kind` drops a kind, `--baseline` lets known findings pass, and `--fail-on` loosens what counts as a failure. A proof artifact (`--emit-proof`) and the machine-readable result (`--json`) carry the same note as `relaxed`, and `--recheck` says so at the top: the queries that were relaxed away are never written, so without the note a re-solve shows nothing but "all re-solved". The record is there so that a later tool reading only the mark does not take everything to have been checked.

Example run:

```
$ ./verify examples/01-integer/midpoint.cpp
── function midpoint_naive  [_Z14midpoint_naiveii] ────────
  contracts from: specification file
  verification conditions: 2 (proved 0 / refuted 2 / unknown 0)
  [counterexample] undefined behaviour: signed integer overflow
         overflow in signed integer addition (!s32i)
         at: examples/01-integer/midpoint.cpp:5:13
                 return (lo + hi) / 2;
                         ^
         counterexample: hi = 2147483647, lo = 1073741828
  [counterexample] postcondition
         postcondition `result ≡ ( lo + hi ) / 2`
         at: line 4
         counterexample: hi = 2114894588, lo = 1309145798
  → not proved

── function midpoint_safe  [_Z13midpoint_safeii] ──────────
  verification conditions: 4 (proved 4 / refuted 0 / unknown 0)
  → proved: no undefined behaviour, postconditions hold (partial correctness)
```

The `at:` line of a counterexample is the source position, read from ClangIR's `loc`. `--show-cir` prints the ClangIR operation alongside it.

### Exit codes

| Code | Meaning |
|---|---|
| 0 | Nothing failed |
| 1 | A counterexample, something undecided, something not verified, an unsupported construct, or a contract that could not be matched |
| 2 | Used wrongly: a syntax error in a specification file, nothing to verify, an `--only` that matches nothing |

`--fail-on` chooses how much counts as a failure: `refuted` for counterexamples alone, `unknown` for those and what could not be decided, and the default `any` for what was not verified as well.

## Why between ClangIR and LLVM IR?

Most of the information needed to reason about undefined behaviour is lost on the way down to LLVM IR.

| Information | ClangIR | LLVM IR |
|-------------|---------|---------|
| Signedness of integer types | kept as `!cir.int<s, 32>` / `!cir.int<u, 32>` | collapsed into `i32`, indistinguishable |
| That signed overflow is undefined behaviour | `cir.add nsw` | `add nsw` (optimisations may drop it) |
| Integer promotion | explicit as `cir.cast integral` | disappears implicitly |
| Control structures | regions: `cir.if` / `cir.for` / `cir.while` | flattened into basic blocks and branches |
| Names of local variables | `cir.alloca "x"` | numbers such as `%1` |
| Whether a variable is initialised | the `init` attribute of `cir.alloca "x" init` | indistinguishable |
| Short-circuit evaluation | preserved as nested `cir.ternary` | flattened into branches |

At the same time, CIR sits below the AST, so overload resolution and template instantiation are already done and the semantics are unambiguous. Keeping structured control flow also pays off: verification conditions can be generated directly in the style of Hoare logic, instead of computing a fixed point over a set of basic blocks. Only a function with a `goto` in it is split into basic blocks, and there the labels are treated as cuts in the proof (see [Control flow written with goto](#control-flow-written-with-goto)).

## Catching undefined behaviour

These apply with no contract written. That no undefined behaviour occurs is checked for every input satisfying the preconditions.

### Pointer validity and lifetime

ClangIR keeps scopes as `cir.scope` and destructor calls as `cir.cleanup.scope`, and distinguishes null through `cir.const #cir.ptr<null>`. The verifier therefore tracks whether each piece of storage is alive and checks validity at every dereference.

```
$ ./verify examples/04-pointer/lifetime.cpp --all
── function dangling ──
  [counterexample] undefined behaviour: returning a pointer to an object whose lifetime ends
         returning a pointer to `x`, local to the function
── function use_after_scope ──
  [counterexample] undefined behaviour: access to an object whose lifetime has ended
         read of `y`, whose lifetime has ended
── function ok_scope ──
  → proved: no undefined behaviour, postconditions hold (partial correctness)
```

A pointer parameter is treated as something the caller may pass null for. Paths are split between pointing at valid storage and being null, so `deref` in [`examples/04-pointer/pointer.cpp`](examples/04-pointer/pointer.cpp) is refuted.

```
  [counterexample] undefined behaviour: dereference of a null pointer
         counterexample: p = nullptr
```

To get it through, either narrow it with a precondition or rule it out in the function; both are proved.

Where pointer parameters point at the same type, the case where the caller passes the same object -- aliasing -- is examined too. Since `f(&x, &x)` is allowed, assuming they are distinct would be a false proof.

```cpp
int write_then_divide(int* p, int* q)   // → counterexample: p and q are the same
{
    *p = 1;
    *q = 0;
    return 100 / *p;
}
```

Adding `requires { p ≢ q }` proves the same body, moving the obligation to show they do not alias onto the caller.

With three or more parameters, every way of partitioning them into groups that may be the same is laid out: five ways for three, from all distinct to all the same, and fifteen for four. In `rotate_three` the path where `a` and `b` are the same breaks `*a ≡ old(*b)`, and that partition comes out in the counterexample.

```
  [counterexample] postcondition
         postcondition `* a ≡ old ( * b )`
         counterexample: a and b are the same
```

The number of partitions climbs steeply with the count -- 52 for five, 203 for six, 877 for seven -- so six is as far as it goes by default, and beyond that a gap is reported instead. Six takes about four seconds in practice and seven about ten; `--alias-limit` moves the bound for anyone willing to pay for it.

```
fn deref_safe (p : int*) -> int {
    requires { p ≢ nullptr }
}
```

```cpp
int deref_checked(int* p)   // proved with no contract
{
    if (p == nullptr) { return 0; }
    return *p;
}
```

### The bounds of a region passed as a pointer

Unlike an array, a pointer carries no size. Declaring `size p` in the contract is what lets the subscript be checked against it. In real code it is the buffer and length passed as arguments, rather than a local array, where bounds are crossed.

```
fn checked (a : int*) (n : int) (i : int) -> int {
    requires { a ≢ nullptr }
    requires { size a ≡ n }
    requires { 0 ≤ i × i < n }
}
```

Declare the size without constraining the subscript and a counterexample comes back.

```
  [counterexample] undefined behaviour: out-of-bounds access
         out-of-bounds access to `a` (element count from the `size` contract)
         counterexample: a.size = 0, i = 2147483646, n = 0
```

Filling a range works the same way: `k <= n` yields a counterexample writing one past the end, while `k < n` proves both that the writes are in range and that the loop terminates.

### Access through a type the object does not have

Reading or writing an object through a type unrelated to its dynamic type is undefined behaviour ([basic.lval]/11). Optimisations assume this rule, so the usual way it surfaces is code that appears to work and breaks when optimised.

```cpp
int read_as_int(float f)
{
    return *reinterpret_cast<int*>(&f);
}
```

```
  [counterexample] undefined behaviour: access through another type
         `f` is an object of `!cir.float`, read as `!s32i` ([basic.lval]/11)
```

What is allowed is the type of the object itself, the same type differing only in signedness, and access as `char`, `unsigned char` or `std::byte`. When an object is viewed as bytes it may be touched as a sequence of as many bytes as it is wide ([basic.types.general]/4), so anything inside `sizeof` is not out of bounds. The subscript counts bytes, so dividing by the width of an element settles which byte of which element it is: on a little-endian target the second byte of a `v` viewed as `unsigned char` is bits 8 to 15, and a byte of the second element of an array viewed as bytes can be read as well. A subscript that stays symbolic says the same thing: which element it is can be left as the subscript into storage and which bits as the amount to shift by, so a contract such as `k ≡ 0 → result ≡ v - (v / 256) * 256` is proved without splitting on the subscript.

Access to an object placed in a byte array is let through. What is built with placement new lands there, and reporting it would hold correct code at fault. Because it leans that way, a shape that really is undefined behaviour — writing an `int` into `char buf[4]` — is missed.

To copy the bits, use `memcpy`: that is a copy and not a reinterpretation, so nothing happens. The whole of it is in [`examples/46-aliasing/`](examples/46-aliasing/).

### Acquiring and releasing storage

The same mechanism covers storage management. Declare `allocates` on the function that acquires and `frees` on the one that releases.

```cpp
int* allocate_int() allocates(result);
void free_int(int* p) frees(p);
```

Freed storage is treated as storage whose lifetime has ended, so the lifetime check catches any access after the release.

| Check | What it means |
|-------|---------------|
| Forgotten release | Still held on leaving the function, except what is handed back as the return value |
| Double free | Releasing storage that is not currently held |
| Access after the release | Reading or writing storage that has been freed |

```
── function early_return ──
  [counterexample] forgotten release of storage
         storage was acquired and not released before leaving: return value of allocate_int()
         counterexample: x = -1
── function use_after_free ──
  [counterexample] undefined behaviour: access to freed storage
         read of `return value of allocate_int()`, already freed
```

### Validity of references and iterators

A reference or iterator taken from a sequence becomes invalid once the sequence is modified. The container's storage carries a generation, the reference remembers the generation it was taken at, and the two are compared at each use.

```cpp
int dangling_reference(std::vector<int>& v)   // → counterexample
{
    int& r = v[0];
    v.push_back(1);
    return r;
}

int taken_again(std::vector<int>& v)          // → proved
{
    v.push_back(1);
    int& r = v[0];
    return r;
}
```

Operations returning a reference (`operator[]` / `front` / `back` / `data` / `begin` / `end`) are declared with `derives`, and those changing the sequence (`push_back` / `insert` / `erase` / `clear` / `resize` / `reserve` / `assign`) with `invalidates`. The same clauses on your own container give the same check.

An iterator is wrapped in `__wrap_iter` (libc++) or `__normal_iterator` (libstdc++) and comes back by value. There is no place to mark, so the variable holding it remembers which sequence and which generation it came from, and the dereference operators (`operator*` / `operator->` / `operator[]`) inherit that. Assignment and copy construction carry the origin over to the destination. Without that, tracking an iterator that was taken again stops right there.

#### Across a function with no contract

Calling a function with no contract leaves the caller unable to say anything about what happened inside. A function that modifies a sequence and invalidates iterators, one that allocates and returns, one that frees its argument -- all look like nothing from the outside. But the body is right there, so what it does can be read off it. Before verification each body is read and the effects that can be substituted for actual arguments (`invalidates` / `derives` / `allocates` / `frees`) are handed to the caller as a contract.

In [`examples/13-invalidation/across_functions.cpp`](examples/13-invalidation/across_functions.cpp) the `push_back` inside `append` invalidates the caller's iterator, and the pointer `head` returns goes stale once the caller grows the sequence. The pair of `make`, which allocates and returns, and `dispose`, which frees its argument, is proved even though the allocation and the release sit in different functions. The kind of allocation is read off too, so releasing `new[]` storage with plain `delete` is reported.

Only effects are inferred; preconditions and postconditions are not. Using a condition read from a body would quietly strengthen a specification nobody wrote, blurring what is declared and what merely happens to hold. Nor does the frame condition apply to inferred effects. Which storage a body writes is not being inferred, so "it is not declared, therefore it does not change" does not follow. Only what a person wrote counts as a declaration.

The effects read off a body are treated as complete only when every call inside it was already known. A function read in full invalidates exactly when it is known to. One that could not be read in full -- because it calls an external function, say -- is treated as doing anything, and iterators taken from a sequence passed to it are considered invalidated. That is why a generation is carried forward rather than dropped: dropping it recreates a symbol of the same name, which then matches the stale iterator's generation. Something that ought to be invalid would come back valid, the most dangerous direction for a mistake to go.

#### How a local's address gets out

A local's lifetime ends when the function returns ([basic.life]/5). Besides returning its address there is storing it in a global or a member, and having a callee store it. Whether the destination outlives the function is decided by walking a cell's parents to the root. Storing it in a local's member matches the lifetimes, so that is not reported.

The path through a callee is read off the body. `keep(int* p) { saved = p; }` puts what it is handed somewhere that outlives the call. The function is correct in itself, so what gets reported is the caller that handed it a local's address. Handing it static storage is fine.

```
── function stashed_through_call ──
  [counterexample] undefined behaviour: a local's address is stored where it
                   outlives the function
         the address of the local `x` is handed to `keep`, which stores what it
         is given somewhere that outlives the call
```

State such as whether a `std::optional` holds a value crosses a call the same way. `*o` after calling `fill(std::optional<int>& o) { o = 1; }` is proved, because the body of `fill` says a value goes in.

C++ references never hold null, so a parameter that came from a reference is not split into a null case: ClangIR marks it `llvm.nonnull`, and that is read.

### Keeping floating point away from NaN

Floating point arithmetic is solved under the rules of IEEE 754. NaN is not undefined behaviour but a value the standard prescribes; an unintended one is usually a mistake all the same, so a contract can require its absence.

```
fn divide_guarded (a : double) (b : double) -> double {
    requires { ¬ isnan a }
    requires { ¬ isnan b }
    requires { b ≢ 0.0 }
    requires { ¬ isinf a × ¬ isinf b }

    ensures  { ¬ isnan result }
}
```

The predicates `isnan` / `isinf` / `isfinite` and decimal literals (`0.0`) are available. Comparisons and arithmetic are read under IEEE 754 whenever either side is floating point, which is enough to prove that `x != x` in `is_nan` is the test for NaN.

Every floating point operation can also be checked for NaN and infinity without writing a contract.

```
$ ./verify examples/14-float/nan.cpp --check-nan --all
  [counterexample] floating point: the result is NaN
         counterexample: a = +∞, b = -∞
  [counterexample] floating point: the result is infinite
         counterexample: a = -8.98847e+307, b = 2
```

Rounding is fixed to round-to-nearest-even.

A `long double` is handled too. ClangIR carries the type used for its representation inside it (`!cir.long_double<!cir.double>`), and the width is taken from there. Here it is the same 64 bits as a `double`, but in C++ it is a distinct type, and [access through one as the other](#access-through-a-type-the-object-does-not-have) is not treated as the same. An x87 extended double (80 bits) is solved as the format with 15 exponent bits and 64 significand bits.

### A member the constructor forgot to initialise

A call to a constructor is replaced by its contract, as any call is. That alone would mean the callee wrote all of it, and a forgotten member would disappear. The body of a constructor is visible, so the members it writes are counted and the rest are left uninitialised.

```cpp
struct Pair {
    int a_;
    int b_;
    Pair(int a) : a_(a) {}       // b_ is never initialised
    int sum() const { return a_ + b_; }
};
```

```
  [counterexample] undefined behaviour: read of an indeterminate value
         uninitialised `p.b_` is read
```

It is caught even when the read is inside the callee: what members a callee reads is known when its body is visible, so the call site can establish it.

```
  [counterexample] undefined behaviour: read of an indeterminate value
         uninitialised `p.b_` is read by `Pair::sum`
```

The constructor for the complete object appears as a call to the constructor for the base object and nothing else (C1 and C2 under the Itanium ABI). Following that call is the only way to learn anything, so a call to another constructor of the same class is followed. Where `this` goes to some other function instead, or the object is copied or filled wholesale, what was initialised cannot be settled; there the verifier falls back on treating it as initialised. Falling back that way can miss a forgotten member, but it never reports one that is not there.

Assigning a member after construction and then reading it is not a forgotten member, so nothing happens. The whole of it is in [`examples/45-ctor/`](examples/45-ctor/).

## Proving across function boundaries

Properties that do not close within one function. A callee's contract is assumed, and its preconditions are discharged at the call site.

### When the declaration and the definition are in different files

The most ordinary C++ arrangement has the declaration in a header, the definition in a `.cpp`, and the caller in yet another `.cpp`. There are two routes to writing a contract once and using it on both sides, and [`examples/28-translation-unit/`](examples/28-translation-unit/) has both of them working.

**On the header's declaration.** `pre` and `post` written on a declaration are carried to the definition by Clang, so the same contract serves the translation unit that defines the function and the one that only calls it. Arguments are named `arg0`, `arg1` and so on by position: a declaration has no storage for its parameters, so ClangIR keeps no parameter names, and a name written here could not be resolved on the calling side.

```cpp
// shape.hpp
namespace shape {
int clamp_to(int value, int hi)
    pre(0 <= arg1)
    post(r: 0 <= r && r <= arg1);
}
```

**In a contract file passed with `-s`.** When annotations in the header are unwanted, write them in a `.proof`, where parameter names work as written. The calling translation unit holds no body, so the contract is assumed rather than verified, and the report names it as where trust is placed.

```sh
./verify caller.cpp -s library.proof
```

A contract whose function is not in this translation unit's ClangIR draws a warning. A name in the source's own `<source>.proof` that cannot be matched is taken for a misspelling and fails, with the closest name offered; a file given with `-s` only warns, since library contracts cover other translation units. `--strict-spec` makes those fail too.

#### A class declared in a header

A member's name appears only in ClangIR's `cir.get_member`, so a contract cannot name a member unless code in this translation unit touches it. A type block takes the layout instead, which is what a translation unit holding only the header needs.

```
type Stack {
    member data_ : int* at 0
    member cap_  : int  at 1
    member len_  : int  at 2

    invariant { 0 ≤ len_ × len_ ≤ cap_ }
}
```

A constructor is written `Stack::Stack` and a destructor `Stack::~Stack`. The same body appears under several mangled names -- C1/C2 for a constructor, D0/D1/D2 for a destructor -- and the contract attaches to all of them. A postcondition on the constructor carries the members' values to the caller, without which a type whose member functions have preconditions cannot be built and called in the ordinary way. Returning from a member function, the object's type invariant is taken to hold, since the exit of every public member function is obliged to establish it.

The whole of it is in [`examples/29-class/`](examples/29-class/).

#### A contract on a template

Only instantiations appear in ClangIR, never the template itself, so only instantiations can be proved. A function template is named `add<int>` and a member function of a class template `Box<int>::twice`.

```
-- attaches to that one instantiation
fn twice<int> (v : int) -> int {
    requires { -1073741824 ≤ v × v ≤ 1073741823 }
    ensures  { result ≡ 2 * v }
}
```

Written without its template arguments, a contract attaches to every instantiation. The parameter types are then written `auto` so that it fits each of them.

```
-- attaches to every instantiation, at int and at long alike
fn twice (v : auto) -> auto {
    requires { -1073741824 ≤ v × v ≤ 1073741823 }
    ensures  { result ≡ 2 * v }
}
```

Writing both forms puts two contracts on one function, and the report would not say which of them took effect, so that is refused as an error.

A class template works the same way: `type Ring<int, 4>` attaches to that instantiation and `type Ring` to all of them. A non-type template argument is written as its value. The constructor is `Ring<int, 4>::Ring` and the destructor `Ring<int, 4>::~Ring`.

A template that nothing in this translation unit calls is never instantiated, so no contract attaches to it. To verify a class's whole API, write an explicit instantiation.

```cpp
template class Ring<int, 4>;   // every member function appears in ClangIR
```

To leave the source alone, name it with `--instantiate`: the verifier assembles a translation unit that includes the source and does nothing but instantiate. Locations in the report come from the included file, so they point at the lines of the source as they are.

```sh
./verify foo.cpp --instantiate 'Ring<long, 2>'    # a class template
./verify foo.cpp --instantiate 'twice<short>'     # a function template
```

The arguments have to be written out. `--instantiate twice`, a bare name, does not fix which type to instantiate at, so nothing can be instantiated; the tool says so and stops.

**Which instantiation is verified bears on what the proof means.** The contract of `twice` (`ensures result ≡ 2 * v`) goes through at int and at long, but adding `--instantiate 'twice<short>'` produces a counterexample: `short + short` is promoted to `int` before the addition, and converting the result back to `short` truncates it. A contract can hold for every instantiation in use and break the moment the template is instantiated at another type.

The whole of it is in [`examples/36-template/`](examples/36-template/).

#### Why the template itself cannot be proved

That ClangIR holds only instantiations is not an accident of implementation but a consequence of what C++ templates are. The meaning of a template's body is not fixed until its arguments are: name lookup of dependent names (two-phase lookup), overload resolution, `if constexpr`, `sizeof`, and above all **specialisation** -- `vector<bool>`, where one argument makes the body another thing entirely. Anything proved of a template once is false as soon as one specialisation exists.

The code generator stops at the same place: a declaration with a dependent type is dropped (`CIRGenTypes.cpp` returns on `isDependentType()`). Emitting CIR with parameterised types would mean adding type parameters to the CIR types themselves and a generation path over dependent ASTs -- and then, to fix the meaning of a body without its arguments, a mechanism that constrains the interface completely, the way Rust's trait bounds do. A C++ concept constrains syntax, not meaning. This is not something a compiler option adds; it is another language. Rattle and Rust can prove things about generics as generics because their languages bind that down.

#### Virtual calls, and inheriting the base's contract

Where a virtual call goes is not known until the dynamic type is. For the caller it is summarised by **the contract written on the static type alone**.

```cpp
int double_area(Shape* s)
{
    return s->area() * 2;   // the contract of Shape::area bounds the product
}
```

So that this summary cannot be a lie, every overriding implementation carries the base's contract as an obligation.

```
Verified against the contract inherited from the base: Broken::area ← Shape::area, Square::area ← Shape::area
── function Square::area ──
  → proved
── function Broken::area ──
  contract from: the contract written on the base class (inherited)
  [counterexample] postcondition `0 ≤ result × result ≤ 10000`
```

The two together give the guarantee that calling through the base type behaves as the base says -- behavioural subtyping, the Liskov substitution principle. The target is read from the vtable: the ABI decides what sits in which slot, so a different function in the same slot of `Derived`'s table is an override.

**Only the base's precondition is assumed.** An override cannot strengthen it, because a caller holding the base type cannot see the stronger condition; a `requires` written on the override is left unused and reported as a note.

The **body** of the base implementation is never used, and neither are the effects read from it (that it writes nothing, say): those belong to the base's implementation, and an override that writes more would break them. If the base carries no written contract at all, the call is treated as a call without a contract -- the conservative reading, in which what the callee wrote is unknown.

The same holds under multiple inheritance. A call through the second base and beyond goes via a thunk in the table that shifts `this` before reaching the body (`_ZThn8_...`), and the table itself is split into one group per base subobject: the first group is matched against the primary base and each following group against the next base, in declaration order. A thunk is read for the function it reaches, which ties it back to the override.

```
inheriting the contract written on the base: Record::bytes ← Sized::bytes
```

Under virtual inheritance the base's contract reaches the override too. The base subobject appears as a separate type named `"Base.base"`, and a class with virtual functions of its own puts a vptr first, so both are read past to find the bases.

```
inheriting the contract written on the base: Scaled::read ← Reading::read
```

Conversion to a virtual base (`Scaled*` to `Reading*`) goes through as well. The distance to the base is held inside the virtual table, in a slot before the point calls are made from, so the vptr is read from `this`, that slot is fetched, and the two are added. A base subobject is treated here as the same place in the same storage -- exactly as a non-virtual base is, with members looked up by name -- so, byte positions playing no part, that distance is read as zero.

The whole of it is in [`examples/42-virtual/`](examples/42-virtual/).

### Verification across function boundaries

Function calls are not inlined; they are replaced by the callee's contract.

- The callee's `requires` becomes a proof obligation at the call site
- The callee's `ensures` may be assumed at the call site

Each function is thus verified independently, while the chain of obligations guarantees that only values in the valid range flow through the program as a whole. In [`examples/05-contract/pipeline.cpp`](examples/05-contract/pipeline.cpp), only `report` — which does not forward the preconditions of `percentage` — fails.

```
── function report ──
  [counterexample] precondition of the callee
         `percentage` requires `whole > 0` to hold before the call
         counterexample: whole = 0
── function safe_report ──
  → proved: no undefined behaviour, postconditions hold (partial correctness)
```

### What a callee may modify

List in `modifies` the storage a function writes. At the call site only that storage is reset to an unknown value; everything else keeps what the caller already knew.

```
fn set_to (p : int*) (v : int) -> void {
    requires { p ≢ nullptr }
    modifies { p }
    ensures  { *p ≡ v }
}
```

In [`examples/05-contract/frame.cpp`](examples/05-contract/frame.cpp) both sides are proved: the one that was written, and the one that was not.

```cpp
int use_written()       // → result ≡ 42 is proved
{
    int x = 0;
    set_to(&x, 42);
    return x;
}

int use_untouched()     // → result ≡ 2 is proved
{
    int x = 1;
    int y = 2;
    set_to(&x, 42);
    return y;
}
```

The range that gets written can be narrowed. Writing `modifies { p[0 .. n - 1] }` says that everything outside it is unchanged, so the caller keeps what it knew even across a function that fills part of an array.

```cpp
int keeps_tail()            // → result ≡ 42 is proved
{
    int a[8];
    a[7] = 42;
    fill_prefix(a, 4);      // modifies { p[0 .. n - 1] }
    return a[7];
}
```

`modifies` is not only assumed at the call site; the body is checked against it. Writing to storage that was not listed yields a counterexample, so the contract and the implementation cannot drift apart.

```
── function write_both ──   // *p = 1; *q = 2; with only modifies { p }
  [counterexample] frame condition
         `q` is not listed in `modifies`, so this function does not change it
```

When a function without a contract is called, everything known about storage reachable from outside is dropped: global variables and whatever the pointers passed to it point at, along with counts and states such as whether a `std::optional` holds a value. That is the conservative reading, and it states the fact that nothing is known about what the callee did.

A function that has a contract but lists no `modifies`, on the other hand, is declaring that it writes nothing. Global variables can be named in contracts.

```
fn bump_counter () -> void {
    modifies { counter }
    ensures  { counter ≡ 1 }
}
```

```cpp
int after_unknown()   // → counterexample: bump has no contract
{
    counter = 0;
    bump();
    return counter;
}

int after_bump()      // → result ≡ 1 is proved
{
    counter = 0;
    bump_counter();
    return counter;
}
```

### Handling external input

Nothing can be assumed about values that come from user input or from a file. The return value of a function without a body (an external declaration) is treated as *any* value the type admits: 0 to 255 for `unsigned char`, `INT_MIN` to `INT_MAX` for `int`.

What gets proved, then, is not a property of the input itself but the fact that the received value is validated before use. See [`examples/05-contract/input_validation.cpp`](examples/05-contract/input_validation.cpp).

```cpp
int apply_checked(int value)        // clamp before passing it on → proved
{
    int percent = read_int();
    if (percent < 0)   { percent = 0; }
    if (percent > 100) { percent = 100; }
    return scale(percent, value);   // scale's precondition 0 <= percent <= 100 is met
}
```

Forget the validation and a counterexample comes back with a concrete input value.

```
  [counterexample] undefined behaviour: out-of-bounds access
         out-of-bounds access to `a` (4 elements)
         counterexample: return value of read_byte() = 4
```

If you would rather trust an external guarantee than validate, write a contract on the function that has no body. Such a contract is not verified but assumed, so the report shows where the trust is placed.

```
Contracts on functions without a body are assumed, not verified (where trust is placed): read_percent
```

The trust boundary therefore collects in one place, which narrows what has to be audited. Whether you chose to validate the input (`apply_checked`) or to state the external guarantee as an assumption (`apply_trusted`) is visible both in the source and in the report.

### Pointers to functions and to member functions

Even when the target of a call sits in a variable, the target's contract is used as it is, as long as what went into that variable is followed: a local, a member of a struct, or the result of a choice all behave the same.

```cpp
int chosen(int x, bool pick)
{
    int (*f)(int) = pick ? &add_one : &add_two;
    return f(x);
}
```

```
fn chosen (x : int, pick : bool) -> int {
    requires { x ≤ 2147483645 }

    ensures  { pick → result ≡ x + 1 }
    ensures  { ¬pick → result ≡ x + 2 }
}
```

```
  calls replaced by their contract: add_one, add_two
  → proved: no undefined behaviour, and the postcondition holds (partial correctness)
```

Where the choice is made the paths are split, because holding the target as a symbol would make neither contract usable.

A pointer to member function appears, under the Itanium ABI, as the pair {address of the function, adjustment of `this`}. The verifier gives each function an even address and follows the pair as a constant. On AArch64 the low bit of the adjustment says whether the member is virtual. Where that bit is set, the other half holds not the address of the function but a position inside the virtual table: the call reads the vptr from `this` and adds that position to reach the target, so a pointer read from the start of an object is taken as the vptr and the target is read from the table of the static type. From there it is treated exactly as an ordinary [virtual call](#virtual-calls-and-inheriting-the-bases-contract) -- summarised by the contract *written* on the base, with the body never used.

When the target cannot be followed — a function pointer taken as a parameter, say — it is treated as a call to a function with no contract: what was known about the storage reachable from here is dropped, and a note says so. Calling a null function pointer is caught as undefined behaviour.

```
  [counterexample] undefined behaviour: null pointer dereference
         a null function pointer is called
```

The whole of it is in [`examples/44-funcptr/`](examples/44-funcptr/).

## Control flow and termination

Termination is treated apart from partial correctness. Given a measure -- a quantity that decreases -- the proof extends to the function returning at all.

### Proving that a loop terminates

A measure written in `decreases` brings termination into the proof. It carries two obligations: that the measure strictly decreases on each iteration, and that it never goes below zero. Both holding means the loop finishes in finitely many steps.

```
fn sum_to (n : int) -> int {
    requires { 0 ≤ n × n ≤ 1000 }

    invariant { 0 ≤ i × i ≤ n }
    invariant { s ≡ i * (i - 1) / 2 }
    decreases { n - i }

    ensures   { result ≡ n * (n - 1) / 2 }
}
```

Only when every loop in a function has a measure and all of them are proved does the report change to total correctness.

```
  → proved: no undefined behaviour, always terminates, postconditions hold (total correctness)
```

For a loop that does not terminate, which of the two obligations fails tells the cause apart. In [`examples/02-loop/termination.cpp`](examples/02-loop/termination.cpp), `forgot_to_advance` never advances `i`, so the measure does not fall; `countdown_by_two` subtracts two at a time and steps over zero, so the lower bound fails.

```
  [counterexample] termination (the measure decreases)
  [counterexample] termination (lower bound of the measure)
```

### Proving that a recursion ends

`decreases` applies to self-calls as well as to loops. Checking that the measure falls across the call and never goes below zero shows that the recursion has finite depth.

```
fn digit_sum (n : int) -> int {
    requires { 0 ≤ n }
    decreases { n }
    ensures  { 0 ≤ result × result ≤ n }
}
```

The postcondition may also be assumed of the recursive call. Phrasing it as "the digit sum never exceeds the number itself" is what lets the addition be shown not to overflow at the same time.

```
── function digit_sum ──
  → proved: no undefined behaviour, always terminates, postconditions hold (total correctness)
```

`no_progress`, which forgets to reduce its argument, fails the decrease; `even_only`, which reduces by two, steps over zero and fails the lower bound.

### Control flow written with goto

A function with a `goto` has a body split into basic blocks, and a jump can go forwards or backwards. The verifier cuts the body at the labels and follows the jumps.

A forward jump — to the cleanup, or out of nested loops at once — is followed as an ordinary path. A backward jump is a loop, so it is pointed at by the name of its label and given `invariant` and `decreases`. It is then treated exactly as a `for` loop pointed at by its number (`invariant 0: { ... }`).

```cpp
int find_first(const int* a, int n, int key)
{
    int i = 0;
loop:
    if (i >= n) goto done;
    if (a[i] == key) goto done;
    i = i + 1;
    goto loop;
done:
    return i;
}
```

```
fn find_first (a : const int*, n : int, key : int) -> int {
    requires { a ≢ nullptr × 0 ≤ n × size a ≡ n }

    invariant loop: { 0 ≤ i × i ≤ n }
    decreases loop: { n - i }

    ensures   { 0 ≤ result × result ≤ n }
}
```

```
  verification conditions: 11 (proved 11 / refuted 0 / unknown 0)
  → proved: no undefined behaviour, and the postcondition holds (partial correctness)
```

A label carrying an invariant is a cut in the proof. A path that comes back to it closes by establishing the invariant, and what follows is read instead from a state standing for an arbitrary turn round the loop. Which storage is returned to an unknown value is decided from the segments reachable from that label alone: were the stores that keep the parameters at entry included, what the parameters point at would no longer be known.

Without an invariant the jump is unrolled. If a path still has not finished after `unroll` turns, the same note comes out as for a loop.

The cleanup idiom inherited from C is confirmed without a line of contract. Even where the releases a path owes depend on which acquisition failed, nothing leaks on any path and nothing is released twice. `two_buffers` in [`examples/43-goto/jump.cpp`](examples/43-goto/jump.cpp) has that shape; `double_release` mistakes its target and passes a release twice, and `skips_init`, which jumps over an assignment, is caught as a read of an indeterminate value.

## Resources and concurrency

That what was acquired is released, and that the order of acquisition agrees.

### A destructor releasing what it declared

A destructor that says `frees(owned)` can be established from its body alone. When a destructor is verified on its own, `this` is an object that came from outside, so where the resource its member points at came from is unknown. Taking the declaration at its word — this object is holding it — makes it possible to ask whether the body really releases it.

```cpp
struct FileGuard {
    std::FILE* f;

    explicit FileGuard(std::FILE* handle) pre(arg1 != nullptr) owns(arg1) : f(handle) {}
    ~FileGuard() frees(owned) { std::fclose(f); }
};
```

```
── function FileGuard::~FileGuard ──
  → proved: no undefined behaviour, and the postcondition holds (partial correctness)
```

A destructor that forgets to release comes out as a leak, and one that releases twice as a double release.

```
  [counterexample] a resource is not released
         storage acquired is not released before the function returns: *arg0.f
  [counterexample] double release
         `*arg0.f` is released without having been acquired (possible double release)
```

Writing `owns` is itself the declaration that this object holds a resource, so where nothing is declared to release it, an object of that class leaves the resource behind every time it dies. Where no member of the class declares a release at all, that is raised as a note (handing ownership to another member -- a `release()` -- is a design too, so a single one is enough to keep quiet).

```
  [note] `ForgottenGuard::ForgottenGuard` declares `owns`, and no member of
         `ForgottenGuard` declares a release
```

Which member is the resource is not written in the declaration, so the assumption is made only where there is exactly one pointer member: with two or more it would amount to demanding the release of something never held. What kind of acquisition it was — `new`, `malloc` or `fopen` — is not known from the declaration either, so a mismatch between acquisition and release is not asked here. That is established at the caller, against the place it was acquired.

### Mutexes and deadlock

Acquiring and releasing a lock is written with `acquires` / `releases`, an extension that C++ contracts do not have. `lock` and `unlock` have no body, so only the annotations reach the verifier.

```cpp
struct Mutex {
    void lock() acquires(this);
    void unlock() releases(this);
};
```

For each function, the set of held locks is tracked and four things are checked.

| Check | What it means |
|-------|---------------|
| Forgotten release | A lock is still held on leaving the function, including along early-return paths |
| Double acquisition | A lock already held is acquired again (self-deadlock) |
| Stray release | A lock that is not held is released |
| Cycle in the order | Acquisition order is collected from every function in the translation unit and the directed graph is searched for a cycle |
| Unguarded access | A variable marked `guarded_by` is touched without holding that lock |

The lock that guards a piece of shared data can also be declared on the variable; the annotation survives into `cir.global`.

```cpp
unsigned shared_counter guarded_by(m);
```

Such a variable may only be touched while that lock is held. Reading or writing it without the lock is reported as a data race. Since paths are examined separately, a case where only the early-return path steps outside the lock is caught as well.

```
── function conditional ──
  [counterexample] data race: access to shared data without the lock
         `shared_counter` is guarded by `m`, but written without holding the lock
         counterexample: x = -1
```

Waiting while a lock is held is reported as well. No other thread can take the lock meanwhile, so how long they wait is decided by whatever is being waited on: sleeping, I/O, joining a thread, waiting on a condition variable. A loop holding a lock with no termination measure is reported too, as there is no guarantee it ends.

```
  [counterexample] waiting: a blocking operation is called while holding a lock
         `std::this_thread::sleep_for` blocks, and is called while holding m
  [not verified] a loop holding m has no termination measure; without a
                 guarantee that it ends, other threads keep waiting
```

Starvation itself -- that every thread eventually proceeds -- can be neither proved nor refuted here. It is a liveness property whose counterexample is an infinite execution, and establishing it needs model checking under a fairness assumption. What is caught is the structure that invites it.

In [`examples/06-concurrency/mutex.cpp`](examples/06-concurrency/mutex.cpp), `order_ab` and `order_ba` are each correct on their own; only together do they show that a deadlock is possible.

#### Tracking locks inside a class

A deadlock is not decided by any one function. It is decided by which functions take which locks in which order, and by which threads may call them. Every function here is treated as callable from any thread. Nothing narrows the callers, so "several threads calling a class's functions as they please" is exactly what the check assumes.

Locks taken inside a callee never appear in the caller's held set. Left at that, a cycle with a single function in between goes unnoticed. So for each function the set of locks it takes transitively is computed as a fixpoint over the call graph, and edges are drawn from whatever was held at the call. The held set is finite, so the iteration terminates even with mutual recursion.

In [`examples/06-concurrency/class_locks.cpp`](examples/06-concurrency/class_locks.cpp), `backward` holds `right` and calls `take_left`. The held set shows only `right`, but the callee takes `left`, so the real order is `right` then `left`, which closes a cycle with `forward`.

A lock carries two names. The instance name tells objects apart inside one function (`q.left`, `this.guard`); the declaration name identifies the same lock across functions (`Pair::left`). Forgotten releases and double acquisitions are judged by instance, since taking `a.m` and then `b.m` is no double lock. Acquisition order is judged by declaration, because the case worth catching is two threads calling the same function on different objects -- the familiar account transfer shows up as a self-loop on `Account::guard`.

```
── lock acquisition order ──
    takes Account::guard: Account::transfer, use
    takes left: backward, forward, take_left, use
    takes right: backward, forward, touch_right, use
  [counterexample] deadlock: the acquisition order has a cycle
         Account::guard → Account::guard
         Two locks of the same declaration are taken in a row. On separate
         objects that is correct in itself, but two threads calling it with
         the pair swapped wait on each other.
  [counterexample] deadlock: the acquisition order has a cycle
         left → right → left
```

The lock that guards a class member is declared in the type section of the spec file. The same idea as `GUARDED_BY` in Clang's Thread Safety Analysis: the member may be touched only while that lock is held. Unlike a variable, it cannot be written as an attribute, because ClangIR does not yet handle one on a member (`emitLValueForField: AnnotateAttr` is not implemented).

```
type Counter {
    guarded_by m { n }
}
```

Misspelling the type's name leaves the clause matching no type at all, and nothing happens. A type's name is in ClangIR's type definitions, so not matching is reported.

```
  [note] the type clause `type Holdr` matches no type in this translation unit (types present: Holder). Check the spelling
```

Misspelling the lock's name leaves that member guarded by a lock that does not exist, and nothing will make it pass. The name appears in the report as written, so a name you do not recognise is a spelling to check. A member's name appears only in ClangIR's `get_member`, so the verifier cannot say that the type has no such member.

```
── function Counter::peek ──
  [counterexample] data race: access to shared data without the lock
         `this.value` is guarded by `this.mutex_typo`, but read without holding the lock
```

The declaration applies not only to `this` but to any object of that type passed in as an argument. If `transfer(Account& to)` touches `to.balance`, then `to.guard` must be held. Its own lock guards nothing over there.

```
── function Account::peek_other ──
  [counterexample] data race: access to shared data without the lock
         `to.balance` is guarded by `to.guard`, but read without holding the lock
```

A mutex is always a class, so access to a member lock does not become `cir.get_member` in CIR: it comes out as byte offset arithmetic. The name is in none of the ops, but the `loc` on `cir.ptr_stride` points at the member's own declaration, which is where it is read from. Only the first member gets no offset arithmetic, so there is nothing left to read its name from and it is shown by offset, as `Counter::@0`. Put the lock anywhere but first and the name comes through.

```
── function early_return ──
  [counterexample] forgotten lock release
         a lock is still held on leaving the function: a
         counterexample: x = -1
── lock acquisition order ──
  [counterexample] deadlock: the acquisition order has a cycle
         a → b → a
         Two threads acquiring in these orders can wait on each other.
```

## Keeping exceptions inside the function

`throws { condition }` declares when a function may throw. Writing `throws { false }` declares that it throws nothing, and any path along which an exception leaves it comes back as a counterexample.

`std::optional::value` throws when no value is held, and `std::vector::at` throws out of range. Both are prescribed by the standard rather than undefined behaviour, but an exception escaping a function declared not to throw calls `std::terminate`.

```
── function unchecked_value ──   // return o.value();
  [counterexample] exception: one escapes a function declared not to throw
         `std::optional::value` throws when `¬ engaged this`, which is not ruled out
         counterexample: o.engaged = false
── function checked_value ──     // if (o.has_value()) { return o.value(); }
  → proved
```

In ClangIR a `noexcept` function has its whole body wrapped in a `cir.try` whose catch calls `cir.eh.terminate`. That does not catch the exception; it ends the program when one arrives, so it is not treated as catching. A `try` written in the source is treated as catching.

The body of a catch clause is verified too. An exception can leave at a call or at a `throw` statement, so the state as it stood just before each of those in the try body is kept, and the catch is entered from each. While `throw` statements were not kept, the handler body was never executed and a rethrow such as `catch (...) { throw; }` passed for not throwing. What the callee did before it threw is not written in its contract. The state goes back to before that call's effects and then what the callee could have written -- what its `modifies` names, or everything reachable where there is no contract -- is returned to an unknown value. Leaving it as it stood before the call would prove something unchanged that had in fact been written. What is held, acquired or released, carries over: that is the handle on a forgotten release. What a callee threw arrives here by the same route: calling a function declared `throws { 0 < x }` inside a try counts as catching it, and the enclosing function keeps its `throws { false }`. A postcondition is asked both on the path that leaves normally and on the path through the catch, and undefined behaviour inside the catch is caught.

```
  [counterexample] undefined behaviour: division by zero
         at: examples/15-exception/noexcept.cpp:84:16
                       return 100 / d;
```

What is held is seen as it stood at that point as well. Acquiring inside the try and releasing after it means a throwing path never reaches the `free`, which comes out as a leak; releasing in the catch too leaves nothing behind.

```
  [counterexample] a resource is not released
         storage acquired is not released before the function returns: storage acquired with malloc
         at: examples/15-exception/noexcept.cpp:143:9
                       return -2;
```

On a path that leaves through a `throw`, whether what was acquired has been released is asked as well. Unwinding does not call `free`, so reaching a `throw` while still holding it leaks. What the report points at is not a `return` but the `throw` the path left through.

```
  [counterexample] a resource is not released
         storage acquired is not released before the function returns: storage acquired with malloc
         at: examples/15-exception/noexcept.cpp:104:9
                       throw std::runtime_error("bad");
```

## How the C++ standard library is treated

Standard library functions carry no annotations. Their bodies are not part of what gets verified, but the standard defines their behaviour, so the prover holds those definitions as contracts ([`cirproof/stdlib.py`](cirproof/stdlib.py)). Matching is done on the mangled name by substring, which absorbs the spelling differences between implementations (libc++'s `std::__1`, ABI tags).

| Subject | Contract |
|---------|----------|
| `std::mutex::lock` / `unlock` (including `shared_mutex` and friends) | Acquire and release; acquiring twice is self-deadlock |
| `std::shared_mutex::lock_shared` / `unlock_shared` | A read lock, taken and released |
| `std::mutex::try_lock` | Both the path where the lock was taken and the one where it was not are built. Only checking the result before unlocking goes through: unlocking without checking is reported as unlocking a lock not held, and taking it without releasing as a resource not let go |
| `realloc` | Only on success does it free the original and return new storage; on failure it returns null and the original is still there. Both paths are built, so dropping the original when it fails is caught as a leak, and touching it after success as an access to freed storage |
| `std::unique_lock` with `try_to_lock` | Both the path where the lock was taken and the one where it was not are built. `owns_lock()` says which path it is, so only checking it before touching the shared data goes through |
| `std::unique_ptr::release` | It hands over ownership only. The storage it held is made to be what the returned pointer points at, so freeing it with `delete` matches and not freeing it is a leak; dereferencing after `release()` is refuted. Where the storage cannot be traced, the report says that whether it is freed was not checked |
| The C string functions | Those that only read (`strcmp`, `strncmp`), those that search (`strchr`, `strstr`), those that allocate (`strdup`) and those taking a length (`strncpy`, `strncat`) are handled; a search returns null when it finds nothing, so dereferencing it unchecked is caught. `strlen` returns the length where the terminator's position is known from a constant's initialiser, and is unknown after a write, since the position is dropped on every write. `strcpy` and `strcat` are checked for fitting once the terminators' positions are known, so one that does not fit is caught as an overflow. A position comes from a constant's initialiser and is dropped on every write |
| `std::unique_lock::release` | It drops ownership without unlocking. The lock it held is what the returned pointer points at, so unlocking through it matches, and leaving it is caught as a lock still held |
| `at` / `operator[]` / `find` on `std::map` and `unordered_map` | at throws out_of_range when the element is absent, which is defined behaviour; operator[] inserts; find returns end() when nothing matches |
| Alignment | When a pointer reinterpreted as `char*` and advanced lands off the element boundary, reading or writing there as the original type is refuted ([basic.align]/1). Reading it a byte at a time is fine anywhere |
| An unsigned integer wrapping around | The wrap is defined as a modulo of a power of two ([basic.fundamental]/2), so it is not reported by itself. A `v.size() - i` is caught only once a postcondition such as `ensures { result ≤ size v }` is written down. `--list-kinds` does show `unsigned-overflow`, but it applies only to an operation ClangIR marks `nuw` -- no wrap-around -- and, measured here, ClangIR does not mark one, so no example ever raises it |
| Destruction of a standard library object | Destruction touches only what that object held, and saying so is enough. Without a contract it counted as a call that might do anything, so one local object was enough to wipe what the caller knew about its arguments. Destructors that release a resource -- `lock_guard`, `unique_ptr`, `thread` -- carry their own contract ahead of this fallback |
| Assignment between containers | An assignment makes the size the same as the other's. Without tying them they would be two independent unknowns, and a counterexample would show an assignment leaving the sizes different. `assign(n, v)` sets the size to n. Copy construction is tied the same way. What blocked it was that **destruction** of a container had no contract: making one local sequence counted as calling a function that might do anything, which wiped what the caller knew about its arguments |
| Self-assignment and `swap` | `o = o` does not lose the value, since what comes from the other side is what this one already held. A swap only exchanges, so neither side goes unknown -- the member `swap` and `std::swap` alike |
| A virtual call whose target cannot be resolved | A call through a reference to an abstract base cannot be resolved to one target, since it has to hold for whatever the derived class is. Rather than give up on the function, it is treated like a call with no contract: reachable storage is forgotten and the report says nothing was checked inside the callee |
| The exception a `catch` receives | Catching by reference (`catch (const std::exception&)`) is handled. The exception object's contents are not followed, so what happens after catching is what gets verified. A `catch (...)`, and a catch whose type matches what is thrown -- a public single base is followed too -- have a certain destination, so it can be said that nothing leaves. Private, virtual and multiple inheritance are not followed and are reported as not checked, rather than as a counterexample, which would fault code that does catch. Which handler applies is not examined, so every handler is executed and the path of one that does not apply is required as well |
| A postcondition on a function that may throw | A postcondition is a promise about returning normally, so it is not imposed on a path that left by `throw`. One function can carry both `throws { x < 0 }` and `ensures { result ≡ x }` |
| The front of a sequence that may be empty | The iterator `begin()` returns is the end exactly when the sequence is empty, so dereferencing it without guarding on `empty()` or `size()` is refuted. After a `push_back` the sequence is not empty, so an iterator taken again can be dereferenced as it is |
| A search algorithm | The iterator `find`, `find_if`, `lower_bound`, `search`, `partition_point` and the like return is left with it unknown whether it is the end: dereferencing it without comparing with the end is refuted, and guarding with `it != v.end()` proves. `min_element` and `max_element` are left out, since they return the end when the range is empty rather than when a search failed |
| The value a `std::optional` or `std::unique_ptr` holds | Not only whether a value is held but what it is: `std::optional<int> o = 3; *o` is proved to be 3, as is `*p` after `make_unique<int>(3)`. Assignment takes over the other's state, so no stale 3 survives `o = 7`, and dereferencing after an empty optional was assigned is refuted. It is forgotten after a call with no contract. `unique_ptr::reset` shares one mangled name between `reset()` and `reset(q)`, and they are told apart by whether the pointer handed in is null |
| A pair (`std::pair`) | The reference `std::get<N>` returns is tied to `first` or `second`, whichever it names. A `std::tuple` is not tied the same way: its elements are not held under names the standard fixes, but inside the implementation's own structure (a nest of `__base_` in libc++). The reference and so is the copy construction a structured binding (`auto [a, b] = p;`) performs into a temporary before calling it. With either untied, the values taken out are cut off from the members |
| An associative container with an integer key | Which keys are held is followed key by key: checking with `contains` or `count` before `at` proves it does not throw; an iterator from `find` is the end exactly when the key is not held, so dereferencing it without the `it != m.end()` guard is refuted; and what `operator[]`, `try_emplace`, `insert_or_assign` and `set::insert` put in and `erase` takes out is followed too (`insert(pair)` keeps the key inside the pair, out of reach); it is dropped after a call with no contract. With a key that cannot be followed -- a string, say -- no contract saying `at` can throw is attached either Covers `map`, `set`, `unordered_map`, `unordered_set` and the `multi` forms whose keys may repeat; `count` is tied as a truth value alone, not being 1 in the `multi` forms. |
| `std::sort` and others taking a pair of iterators | Whether `[first, last)` holds together as a range: a pair taken from different sequences, and one handed the end as its start, are both caught |
| `std::deque` / `list` / `forward_list` | Element count. front, back and pop_back require a non-empty container |
| `std::atomic` operations | load, store, fetch_add and the rest. Atomic operations do not race with one another ([intro.races]/17), so no lock is needed |
| `std::thread::detach` | A detached thread keeps running after the function returns; a local handed to it is reported |
| `std::condition_variable::wait` | The lock passed in is released while waiting. Holding a different lock meanwhile is reported |
| `std::future::wait` / `get` | Waits for the result |
| `std::recursive_mutex` | May be acquired in levels, and needs one release per level |
| `std::lock_guard` / `std::unique_lock` / `std::scoped_lock` | Acquire on construction, release on destruction; `defer_lock` takes nothing, `adopt_lock` inherits, `try_to_lock` is refused as unsupported |
| `operator new` / `operator delete` | Acquire and release |
| `std::weak_ptr::lock` | Returns an empty shared_ptr if the object is gone; using it unchecked is reported |
| `std::unique_ptr` | Takes the pointer it is given, releases it on destruction |
| `std::optional` / `std::expected` | Whether a value is held; `operator*` requires that it is. `expected::error` requires that one is *not* held -- unlike `value()`, which throws |
| `std::variant` | The index of the active alternative. `holds_alternative` returns whether the index equals one, and `get` throws `std::bad_variant_access` when it differs; checking before taking is proved not to throw |
| `std::vector` / `array` / `span` / `string` | The element count; `operator[]` requires the subscript in range, and `front` / `back` / `pop_back` require a non-empty sequence. The values of the elements are named by `elem v j`: writing `∀ j. 0 ≤ j × j < size v → elem v j ≤ 1000` bounds every one of them, and adding elements is then proved not to overflow. They are forgotten when the sequence goes to a function without a contract, when something writes through a reference taken out of it, on an operation that replaces them (`assign`), and on an algorithm that rewrites the sequence (`sort`, `fill`, `reverse`); appending puts back the value just appended, and `assign` the value every element now holds; both forget first and put back after, so a missing put-back cannot become a lie |
| How to write `modifies` | By name, optionally with a subscript or a range. The `p` of `modifies { p }` stands for what the pointer points at: respelling it as `*p`, or narrowing it to one member as `p->x`, cannot be applied, the frame being seen in units of storage. A clause that could not be applied is reported as not in effect |
| A string read to its terminator | `strlen`, `strcmp`, `strnlen` and `memchr` read to the terminator, or to a length. With no terminator inside the sequence they read past the region, which is caught when the initialiser fills the sequence and holds no zero. Nothing is said for a pointer of unknown size: the caller has no way to show the terminator is inside that region, so it cannot be a precondition |
| Storage whose size is unknown | Without `size p` in the contract, a subscript cannot be shown to fit. Reading the first element needs only the caller's obligation (a reference, or `p ≢ nullptr`), but where the subscript may not be zero it is reported as not checked: letting it through in silence would claim that no undefined behaviour occurs. Reinterpreted as `char*` and advanced, the subscript counts bytes, so the bound is counted in bytes too |
| `resize` | Sets the element count as given; a subscript after it is proved in range from that count |
| `substr` / `subspan` / `first` / `last` | Taking a part of a sequence. `substr` throws `std::out_of_range` once pos passes size(), while slicing a `span` does not throw and is undefined behaviour instead. What comes back is another view onto the same contents, so, unlike a reference taken out of the sequence, it is not invalidated when the original changes |
| `std::thread` | Acquired on construction, released by `join` / `detach`; destroying it without either calls `std::terminate` |
| `fopen` / `fclose` | Whether an opened file was closed; `fopen` returns null on failure |
| `memcpy` / `memmove` / `memset` | The range written. memcpy leaves overlapping regions undefined; only memmove allows them |
| `strcpy` / `strlen` and such | The result turns on the distance to the NUL terminator, whose position cannot be stated, so verification stops |
| `malloc` / `calloc` / `free` | Acquisition and release; returns null on failure, and kept apart from `new` so mismatches are caught. `new` and the container operations, by contrast, are taken to allocate successfully (`allocation-succeeds` under `--list-axioms`): the `std::bad_alloc` path is not carried, so a `noexcept` function calling `push_back` counts as not throwing |
| `operator new (nothrow)` | Returns null on failure rather than throwing |

This turns "RAII is safer than doing it by hand" into a proof. The two functions below, from [`examples/08-stdlib/lock_guard.cpp`](examples/08-stdlib/lock_guard.cpp), have the same shape and different outcomes.

```cpp
void guarded_early_return(int x)        // → proved
{
    std::lock_guard<std::mutex> g(a);
    if (x < 0) {
        return;
    }
    counter = counter + 1;
}

void manual_early_return(int x)         // → counterexample: x = -1
{
    a.lock();
    if (x < 0) {
        return;
    }
    counter = counter + 1;
    a.unlock();
}
```

`new` and `delete` go through the same mechanism. In [`examples/08-stdlib/new_delete.cpp`](examples/08-stdlib/new_delete.cpp), a forgotten release, a double delete and an access after the release each come back as a counterexample.

Destructor calls appear in ClangIR as `cir.cleanup.scope`, so symbolic execution can follow the fact that destruction happens along every path.

For `std::optional`, whether a value is held is tracked as a state, and the result of `has_value` or `operator bool` is tied to it. Checking before dereferencing is proved; skipping the check, or getting it the wrong way round, produces a counterexample.

```
── function unchecked ──
  [counterexample] precondition of the callee
         `std::optional::operator*` requires `engaged this` to hold before the call
         counterexample: o.engaged = false
── function checked ──
  → proved: no undefined behaviour, postconditions hold (partial correctness)
```

No precondition is placed on `value()`: throwing when no value is held is what the standard prescribes, not undefined behaviour.

Contiguous sequences work the same way: what `size()` returned is remembered as the element count, and `operator[]` requires the subscript to fall within it. `at()` carries no precondition, since throwing out of range is prescribed.

```
── function off_by_one ──      // if (i <= v.size()) { return v[i]; }
  [counterexample] precondition of the callee
         `std::vector::operator[]` requires `arg1 < size this` to hold before the call
         counterexample: v.size = 13211731719356416, i = 13211731719356416
── function checked ──         // if (i < v.size()) { return v[i]; }
  → proved: no undefined behaviour, postconditions hold (partial correctness)
```

## Writing contracts

### In a separate file (.proof)

Leave the C++ source untouched and write the contract in a separate file, `foo.proof`, in the same directory as `foo.cpp`. The extension may also be `.antt`, which is what files of Rattle's proof assistant AnTT use. The notation follows Rattle and [AnTT](https://github.com/anthropics/rattle), the proof assistant its contracts are written in: clauses are braced, as in `requires { ... }`, and expressions apply functions by juxtaposition, as AnTT does.

```
-- the sum of 0 up to n-1
fn sum_to (n : int) -> int {
    requires { 0 ≤ n × n ≤ 1000 }

    invariant { 0 ≤ i × i ≤ n }
    invariant { s ≡ i * (i - 1) / 2 }

    ensures   { result ≡ n * (n - 1) / 2 }
}
```

#### Naming what the contract is about

The name after `fn` decides which function the contract belongs to. Something inside a namespace or a class is named with `::`. A member function takes `this` as its first argument, and a member is named as `this.n`.

```
fn geo::clamp_to (v : int) (hi : int) -> int { … }

fn Counter::value (this : Counter*) const -> int {
    ensures { result ≡ this.n }
}
```

Where a name has several overloads, they are told apart in this order.

| What distinguishes them | How it is written |
|-------------------------|-------------------|
| const qualification | `const` after the arguments; without it, the non-const one |
| How many arguments | `(v : int) (hi : int)` against `(v : int) (lo : int) (hi : int)` |
| Argument types | `(v : double) (digits : int)` against `(v : int) (digits : int)` |

Where none of these settles it, the mangled name can be written directly (`fn _ZN3geo8clamp_toEii … { … }`). See [`examples/22-names/`](examples/22-names/).

#### Type invariants

Members that contradict each other escape a per-function contract: a `shrink` that forgets to trim `len` is self-consistent when read on its own. An invariant written in a `type` declaration is assumed at the entry of each public member function and becomes an obligation at its exit.

```
type Buffer {
    invariant { 0 ≤ len × len ≤ cap }
    invariant { 0 < cap → data ≢ nullptr }
    invariant { size data ≡ cap }
}
```

Private members cannot be broken from outside, so verifying the public members once keeps the invariant. The argument has the same shape as the one Rust's `unsafe` carries, and it lets code using `Buffer` skip the bounds check on `data`. See [`examples/26-invariant/`](examples/26-invariant/).

The invariant binds more than `this`. If `wreck(Buffer& other)` breaks `other`, a broken `Buffer` is left behind just as surely as if it had broken `this`. Any object of the type passed in as an argument is assumed on entry and checked on exit.

Only a member something in this translation unit touches can be named: a member's name appears in CIR's `get_member` and nowhere in the type's spelling.

#### The clauses

| Clause | Meaning |
|--------|---------|
| `requires { … }` | Precondition, assumed on entry |
| `ensures { … }` | Postcondition; the return value is `result`, or bind it with `λ r. …` |
| `invariant { … }` | Loop invariant; with several loops, number them as `invariant 1 { … }` |
| `decreases { … }` | A measure for termination: proved to fall across loop iterations and self-calls, and to stay at or above zero |
| `modifies { … }` | The storage this function writes; anything unlisted stays unchanged. A range, `p[0 .. n - 1]`, may be given |
| `derives { … }` | What a returned reference or iterator was taken from |
| `invalidates { … }` | The sequence this function changes, invalidating references taken from it |
| `throws { … }` | When this function may throw; `false` declares that it does not |
| `assume { … }` | An assumption about the environment: assumed, never proved |
| `acquires { … }` | A lock this function acquires |
| `releases { … }` | A lock this function releases |
| `unroll N` | How many times to unroll a loop, instead of giving an invariant |
| `predicate name (args) { expr }` | A user-defined predicate, expanded where it is used |
| `ghost fn name (args) : type { axiom { … } }` | A function existing only in the specification, known as far as its axioms say |
| `lemma name (args) { requires { … } ensures { … } }` | A lemma: an obligation, assumed by later functions once proved |
| `lemma name (n : int) by induction n { … }` | Induction over an index, split into a base case and a step |
| `s.member` | A member of a struct, written as `this.n` |
| `a[i]` | An element of an array; the index may be symbolic |
| `∀ i. …` / `∃ i. …` | Quantification, spelled `forall i. …` / `exists i. …` in ASCII. The range is narrowed by an implication |
| `separated (…) (…)` | No two of these regions overlap, as memcpy requires |
| `bytes p n` | n bytes from p, divided by the element size to become an index |
| `old (…)` | The value as the function was entered. Only inside a postcondition, and it lets a change itself be stated, as in `*p ≡ old (*p) + 1` |

Both the AnTT spelling and an ASCII spelling are accepted; ASCII is easier to type when the contract goes in the C++ source.

| AnTT | ASCII | Meaning |
|------|-------|---------|
| `≡` | `==` | equal |
| `≢` | `!=` | not equal |
| `≤` | `<=` | at most (`≥` is `>=`) |
| `×` | `&&` | and (`∧` and `/\` also work) |
| `∨` | `\|\|` | or (`\/` also works) |
| `¬` | `!` | not |
| `→` | `->` | implies |
| `λ x. e` | `\x. e` | function |

AnTT has no `≥` or `>`; the idiom is to write `b ≤ a`. This verifier accepts both, but the examples follow AnTT and write `0 < whole`.

A reference parameter denotes the object by name, as in C++. For a reference to a scalar, as in `int&`, `ensures { a ≡ old b }` compares values; writing `*a` as though it were a pointer reads as the same thing. A reference to a class -- `const vector&` and the like -- stays a place, so it can be handed to functions that take one, as in `size v`. A frame condition names the place either way: `modifies { a }`.

Comparisons chain as they do in mathematics. `0 ≤ k ≤ 1` means the same as `0 ≤ k × k ≤ 1`, and expands to that form with the middle term on both sides. Reading it instead as `(0 ≤ k) ≤ 1` -- a boolean compared with a number -- makes it a condition that always holds, and the contract written down then quietly says nothing. It was read that way at first, and `ensures { 0 ≤ result ≤ 10 }` was proved for a function returning 1000000. It now reads as a chain, pinned by a unit test.

Functions are applied by juxtaposition: `abs x`, `max a b`, `cond (0 < x) (r ≡ x) (r ≡ 0)`. Available are `abs` / `min` / `max` / `cond`, along with `let x = e in f` and `if c then a else b`.

Integers in these expressions are read as mathematical integers that do not overflow. Writing `a + b ≤ intMax` therefore means "the (non-overflowing) sum of a and b fits in an int". The available constants (`intMax`, `sizeMax`, `charBit` and so on; the `INT_MAX` spelling works too) are derived from the target environment. In loop invariants you may refer to the local variables visible at that point by name, because ClangIR keeps them as `cir.alloca "i"`. For pointers, `p ≢ nullptr` and `*p` can be written.

### Asking about the state of an object

The state a standard library type carries can be asked for by name from a contract. It reads what the verifier itself tracks, so what happened in the body shows up in the contract.

| Written as | Meaning |
|---|---|
| `size v` / `capacity v` | The number of elements and the capacity; `size p` also gives the extent a pointer points at |
| `contains m k` | Whether an associative container holds the key `k` (for an integer key) |
| `engaged o` / `held o` | Whether a `std::optional` holds a value, and the value it holds |
| `locked m` | Whether a `std::mutex` is held |
| `valid f` | Whether a `std::future` can still yield its result |
| `index v` | Which alternative of a `std::variant` is active |
| `elem v j` | The value of the element at index `j`, or in an associative container the value the key `j` maps to (for `vector`, `array`, `span`, `string` and `string_view`, through the subscript, `at`, `front` and `back`; in a string, `pos == size()` alone names the terminating null ([string.access]/2); `front` names index 0 and `back` index `size - 1`, which coincide only when the length is one) |
| `nul s` | Where a C string ends, which is what `strlen` returns |
| `bytes_of p` | How many bytes a region has, to be matched against the length given to `memcpy` . It only reads the size, so writing it in a precondition does not establish how large the region is; `size p` is what does |

```
fn lookup (m : const map&, k : int) -> int {
    requires { contains m k }      -- holding the key is the caller's duty
    throws   { false }             -- so at does not throw
}
```

### Giving something a name (predicate / ghost fn / lemma)

The vocabulary the verifier holds -- `size`, `separated`, `bytes` -- is a fixed and finite one. A predicate gives a name to anything beyond it. Predicates are expanded where they are used, so they can take storage as an argument.

```
predicate sorted (a : int*) (n : int) {
    ∀ j. 0 ≤ j × j + 1 < n → a[j] ≤ a[j + 1]
}

fn binary_search (a : int*) (n : int) (key : int) -> int {
    requires { sorted a n }
}
```

A quantity with nothing to match it on the C++ side is declared as a function that exists only in the specification. To the SMT solver it is an uninterpreted function, known only as far as its axioms say. Axioms are premises rather than obligations, so all that is checked is that they do not contradict each other.

```
ghost fn sum_to (n : int) : int {
    axiom { sum_to 0 ≡ 0 }
    axiom { ∀ k. 0 ≤ k → sum_to (k + 1) ≡ sum_to k + (k + 1) }
}
```

A lemma becomes an obligation, and once proved it is assumed by the functions that follow. With `by induction n`, the induction an SMT solver cannot do by itself is split into two questions it can: the base case (n = 0) and the step (n → n + 1).

```
lemma closed_form (n : int) by induction n {
    ensures { 2 * sum_to n ≡ n * (n + 1) }
}
```

A lemma that is not proved is not assumed, since a false premise proves anything.

Lemmas and axioms are read as mathematical integers, which do not wrap. Program values are bit-vectors, but non-linear bit-vector arithmetic is nearly out of reach for a solver, which would leave a mathematical statement such as `2 * sum_to n ≡ n * (n + 1)` forever "unknown". Where the two meet, as in `result ≡ sum_to n`, the program value is lifted to an integer. Signed addition, subtraction and multiplication carry an obligation that they do not wrap, which is what allows the machine word's arithmetic to be assumed equal to the integers'.

A lemma's parameters are integers only. A lemma joins the premises universally quantified over its parameters, so a parameter naming storage would mean quantifying over storage, which this logic cannot express. A property of storage goes into a predicate instead, expanded where it is used.

The whole of it is in [`examples/37-ghost/`](examples/37-ghost/).

### Value-dependent types (proof::ranged / proof::fin)

Every contract so far stated a condition on a value, function by function. Rather than writing the same condition again and again, the condition can move into the type, which is what [`include/proof/dependent.hpp`](include/proof/dependent.hpp) is for.

```cpp
#include "proof/dependent.hpp"

int clamp_to_percent(int v)
{
    if (v < 0) { v = 0; }
    if (v > 100) { v = 100; }
    proof::ranged<int, 0, 100> percent(v);   // the one place that checks
    return percent.get();
}
```

`proof::ranged<int, 0, 100>` is an int between 0 and 100. The range is the invariant of the type, so checking it once at construction is enough and later uses need no contract of their own.

**The verifier knows this library.** Nothing about its types has to be written in a `.proof`. When `proof::ranged<int, 0, 100>` turns up in a translation unit, the verifier writes out the invariant and the contracts of the members itself ([`cirproof/dependent.py`](cirproof/dependent.py)). This is the standing the standard library has, except that the wording depends on the instantiation -- `ranged<int, 0, 100>` and `ranged<int, -5, 5>` differ -- so no fixed table can hold them and each instantiation is written out as it appears. What was assumed is printed at the head of the run and under `--list-axioms`.

```
== The value-dependent types the verifier knows ==
  proof::ranged<int, 0, 100>
    the value inside is an int between 0 and 100, checked where it is constructed
```

There are four of them.

| Type | What the type carries | What it removes |
|------|-----------------------|-----------------|
| `proof::ranged<T, Lo, Hi>` | The value lies in `[Lo, Hi]` | Restating the range at every use; the precondition against overflow |
| `proof::fin<N>` | The index is below `N` | The bound check in whoever takes one |
| `proof::vec<T, N>` | The length is `N` | The precondition of `at`, since the index type carries the range |
| `proof::sized<T>` | A length paired with a region (a dependent pair) | -- the length is known at run time, so the condition on the index is paid as a precondition |
| `proof::non_empty<T>` | There is at least one element | The preconditions of `front` and `back`; the length wrapping round |
| `proof::not_null<T>` | The pointer is not null | The null check where it is dereferenced |
| `proof::nonzero<T>` | The value is not zero | The condition on a divisor |

`proof::fin<N>` is where the dependence on a value actually removes a check.

```cpp
int third_element(proof::vec<int, 4> a)
{
    proof::fin<4> k(2);     // the range is checked here and nowhere else
    return a.at(k);         // no precondition; the bound is proved inside `at`
}
```

`vec<int, 4>::at` has not one precondition, and freedom from out-of-bounds access is still proved, because the parameter type `fin<4>` carries that the index is below 4. A class parameter passed by value is given the invariant of its type, so the callee may rely on it.

A member of a by-value struct can be named from a precondition too (`q.a`). Such a struct is copied into a local at the head of the body, and a precondition is evaluated in the entry state, where that copy does not yet exist; the copy is nothing but an alloca and a store, which carry no proof obligation, so those are run first and the precondition assumed after. In a function that may throw, the store sits inside `cir.try` and cannot be split off, so this does not work there. Nor does it for a pointer member: handing an unknown pointer a target would say that it is not null, which was tried once and taken back out.

Giving such a pointer an unknown region to point at, so that it can be read, was tried and taken back out: handing it a target says that it is **not null**. `ensures { v.p != nullptr }` was then proved outright, and `v.p[5] = 1` went through. What a pointer parameter gets -- a split into the null path and the valid one -- is what a member would need too.

A length fixed only at run time cannot sit in a type. There, the length and the region are paired instead -- Σ(n : nat).Vec n from dependent type theory, written as a C++ struct with an invariant.

```cpp
int first_of(int* p, unsigned long n)
{
    proof::sized<int> s(p, n);
    if (s.size() == 0) { return 0; }
    return s.at(0);          // the branch establishes the precondition 0 < n
}
```

The value of the element reaches the caller as well: the postcondition of `at` is `result ≡ this.data_[i.i_]`, so the value of an element can be stated while the index keeps its type.

```cpp
int third_element()
{
    proof::vec<int, 4> a{{10, 20, 30, 40}};
    proof::fin<4> k(2);
    return a.at(k);        // result ≡ 30 is proved
}
```

A non-empty sequence is the non-empty list, carried as a contiguous region: taking the first or the last element needs no precondition.

```cpp
int first_and_last(int* p, unsigned long n)
{
    if (n == 0) { return 0; }
    proof::non_empty<int> xs(p, n);
    return xs.front() + xs.back();   // no precondition, and no index wrapping round
}
```

The last element sits at `n_ - 1`, and `n_` is unsigned, so an empty region would wrap round to a huge index -- which carrying non-emptiness in the type also rules out. In the same shape there is a pointer that is not null (no check where it is dereferenced) and a value that is not zero (no check where it is divided by).

A real linked list -- a recursive data structure -- cannot be quantified over in this logic, since that needs induction over structure. A contiguous region is as far as a non-empty sequence goes here.

The whole of it is in [`examples/38-dependent/`](examples/38-dependent/) and [`examples/41-nonempty/`](examples/41-nonempty/).

#### Shipping the library on its own

It is shipped at [faithandbrave/proof_cpp_dependent](https://github.com/faithandbrave/proof_cpp_dependent).
The library is a single header and needs nothing beyond C++17. Without proof_cpp it still gives the usual benefit of a type that holds its own invariant. A form that can be shipped on its own is built with:

```sh
./tools/dependent-repo/make.sh            # ../proof_cpp_dependent by default
```

The header and what the verifier knows of it ([`cirproof/dependent.py`](cirproof/dependent.py)) cannot drift apart without the use site losing out, and a copy kept in another repository would drift. So no copy is kept: the shippable form is built from here when it is shipped. That what is built runs with a plain compiler is checked by the example tests every time. Whether to publish it is a person's decision, so the script creates no remote and pushes nothing; it prints those steps at the end.

### Inside the body (proof_assert / proof_assume)

Pre- and postconditions sit only at the entry and the exit. To check what is known in between, an assertion goes in the body.

```cpp
#include "proof_cpp_contract.h"

int clamp_and_halve(int x) {
    if (x < 0) { x = 0; }
    proof_assert(0 <= x);       // becomes an obligation
    return x / 2;
}

int from_trusted_source(int x) {
    proof_assume(0 <= x);       // assumed, not proved; recorded in the report
    return x / 2;
}
```

C++26's `contract_assert` is a statement, not an attribute, so it cannot take the pre/post form. It is declared as a function without a body instead, and the verifier intercepts the call ClangIR leaves behind. Its argument is a value the verifier has already executed, so no parsing of the specification language is involved.

### In the C++ source (pre / post)

Clang does not implement the C++26 contracts proposal, P2900R14 ("No" in `clang/www/cxx_status.html`). As a stand-in, [`include/proof_cpp_contract.h`](include/proof_cpp_contract.h) expands `pre` / `post`, written the same way, into `annotate` attributes. The contracts survive into ClangIR as `#cir.annotation<"pre:...">`, where the verifier reads them.

```cpp
int average(int a, int b)
    pre(0 <= a) pre(0 <= b)
    post(r: r == (a + b) / 2)
{
    return a / 2 + b / 2 + (a % 2 + b % 2) / 2;
}
```

The result binding of `post(r: ...)` is written just as in P2900. Once Clang implements contracts, the `#if` in that header can be switched over to the language feature so that the contracts themselves — rather than annotations — are read from ClangIR. Note that `contract_assert` inside a function body cannot be expressed as an annotation and is therefore not supported.

A specification file and in-source contracts can be used together; the clauses from both are combined.

## What the prover knows

What follows is **not proved but assumed: the starting point of every proof**. That signed integer overflow is undefined behaviour, that an addition of two `short`s is performed after promotion to `int`, that the subscript of `std::vector::operator[]` must be less than the size. The standard states all of them, so the verifier holds them as premises.

Axioms buried throughout the code make the premises of a proof unreadable. They live in one list in [`cirproof/axioms.py`](cirproof/axioms.py) and are printed by `--list-axioms`, each with its reference in the standard and the check -- the kind of obligation -- that enforces it.

```sh
./verify --list-axioms
```

```
== C++ 言語仕様 / the C++ standard ==
  [signed-overflow-is-ub] [expr.pre]/4
    符号付き整数の演算が表現できない結果になると、動作は未定義である。
    If the result of a signed integer operation is not representable, the behaviour is undefined.
    検査 / checked as: signed-overflow
```

A unit test (`AxiomTableTest`) fails if a check for undefined behaviour is added without its axiom: once the two drift apart, an "undefined behaviour" in a report can no longer be traced to the rule in the standard that it comes from. Both directions -- removing an axiom and adding a check with none -- were tried by breaking them.

### Target environment

Read from the attributes of the ClangIR module. Clang records the ABI of the compilation target as `cir.int_type_width`, `cir.size_type_width`, `cir.triple` and `dlti.dl_spec`, so the verifier can adopt them as axioms as they are. Use `--env` to see them.

```
target triple      : arm64-apple-macosx26.0.0
width of int       : 32 bit
width of size_t    : 64 bit
width of pointers  : 64 bit
endianness         : little
```

### The C++ standard

Depending on `--std`, the prover switches which operations are undefined behaviour under which conditions (`LanguageModel` in [`cirproof/target.py`](cirproof/target.py)).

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
| Dereference of a null pointer | Undefined behaviour |
| Access to an object whose lifetime has ended | Undefined behaviour (scopes tracked through `cir.scope`) |
| Returning a pointer to an object whose lifetime ends | Reported as undefined behaviour at the caller |
| Integer promotion | Explicit as `cir.cast integral`, so the prover sees that the arithmetic happens in the promoted type |
| Converting floating point to an integer | Undefined if the truncated value is not representable; likewise for NaN and the infinities |
| Converting an integer to floating point | Never undefined (round to nearest) |
| Forming a pointer past the end of an array | Undefined behaviour (one past the end is allowed) |
| Reaching the end of a value-returning function | Undefined behaviour (appears as `cir.trap implicit`) |
| Access to freed storage | Undefined behaviour |
| Double free, `new[]` released with `delete` | Undefined behaviour |
| A write to a `const` object or a string literal | Undefined behaviour, `const_cast` or not |
| A `memcpy` or `memmove` length that does not fit the region | Undefined behaviour, counted in bytes from the element width |
| Out-of-range access into storage from `new T[n]` | Undefined behaviour, with the count taken from the allocated size |
| Dereferencing the end iterator (`v.end()`) | Undefined behaviour |
| A non-static member function called on a null, freed or dead object | Undefined behaviour, seen through the parameters ClangIR marks `llvm.nonnull` |
| Access to shared data without its lock | A data race |

Differences between language versions do show up in the results. [`examples/01-integer/shift.cpp`](examples/01-integer/shift.cpp) produces two counterexamples under C++17 — the left shift of a negative value and its overflow — but is proved under C++20.

## The examples

The examples are split into one directory per category. Their comments are written in both Japanese and English.

[`examples/cmake-project/`](examples/cmake-project/) wires the proofs into a build.

### 01-integer

| Example | Subject | Result |
|---------|---------|--------|
| [`add.cpp`](examples/01-integer/add.cpp) / [`add.proof`](examples/01-integer/add.proof) | Integer addition | Proved with preconditions; without them, a counterexample for overflow |
| [`abs.cpp`](examples/01-integer/abs.cpp) / [`abs.proof`](examples/01-integer/abs.proof) | Absolute value | Shows that `intMin < x` is required |
| [`max2.cpp`](examples/01-integer/max2.cpp) / [`max2.proof`](examples/01-integer/max2.proof) | Maximum of two values | Proves a postcondition containing a conditional operator |
| [`divide.cpp`](examples/01-integer/divide.cpp) / [`divide.proof`](examples/01-integer/divide.proof) | Integer division | Shows that both division by zero and `intMin / -1` must be excluded |
| [`add_short.cpp`](examples/01-integer/add_short.cpp) / [`add_short.proof`](examples/01-integer/add_short.proof) | Adding two `short`s | Proved without preconditions, thanks to integer promotion |
| [`midpoint.cpp`](examples/01-integer/midpoint.cpp) / [`midpoint.proof`](examples/01-integer/midpoint.proof) | Midpoint in a binary search | The naive version is refuted; `lo + (hi - lo) / 2` is proved |
| [`shift.cpp`](examples/01-integer/shift.cpp) / [`shift.proof`](examples/01-integer/shift.proof) | Left shift | The result depends on the language version |
| [`undefined_behavior.cpp`](examples/01-integer/undefined_behavior.cpp) | No contracts | Checks undefined behaviour only, and reports counterexamples |

### 02-loop

| Example | Subject | Result |
|---------|---------|--------|
| [`sum_to.cpp`](examples/02-loop/sum_to.cpp) / [`sum_to.proof`](examples/02-loop/sum_to.proof) | A summation loop | Proves the postcondition from a loop invariant, and termination too |
| [`termination.cpp`](examples/02-loop/termination.cpp) / [`termination.proof`](examples/02-loop/termination.proof) | Termination | Detects a measure that does not fall, and one that breaks the lower bound |
| [`container_size.cpp`](examples/02-loop/container_size.cpp) / [`container_size.proof`](examples/02-loop/container_size.proof) | A count that changes inside a loop | The count from before the loop is not carried into it; written into the invariant, it follows across iterations |

### 03-array

| Example | Subject | Result |
|---------|---------|--------|
| [`at.cpp`](examples/03-array/at.cpp) / [`at.proof`](examples/03-array/at.proof) | Subscripting and aggregate initialisation | Checks out-of-bounds access and indeterminate reads, and follows initialised element values. A multidimensional array has each dimension's subscript checked; a subscript past the inner extent and pointer arithmetic that crosses a row are both refuted |

### 04-pointer

| Example | Subject | Result |
|---------|---------|--------|
| [`lifetime.cpp`](examples/04-pointer/lifetime.cpp) | Lifetime | Detects dangling, null and uninitialised pointers |
| [`pointer.cpp`](examples/04-pointer/pointer.cpp) / [`pointer.proof`](examples/04-pointer/pointer.proof) | Pointer parameters | Checked on the assumption that null may be passed |
| [`alias.cpp`](examples/04-pointer/alias.cpp) / [`alias.proof`](examples/04-pointer/alias.proof) | Aliasing | Examines the case where two, and three, pointer parameters point at the same object, splitting the paths by partition |
| [`struct_stride.cpp`](examples/04-pointer/struct_stride.cpp) | The range when walking a pointer to a struct | Members are separate storage, so without checking the range where a member is taken, an out-of-range position turns into storage at offset zero and is caught nowhere after. The stride is the struct's real size, padding included. Both ends of a whole-object copy (`cir.copy`) are checked as well |

### 05-contract

| Example | Subject | Result |
|---------|---------|--------|
| [`contract_in_source.cpp`](examples/05-contract/contract_in_source.cpp) | In-source contracts | `pre` / `post` read through ClangIR |
| [`pipeline.cpp`](examples/05-contract/pipeline.cpp) / [`pipeline.proof`](examples/05-contract/pipeline.proof) | Verification across functions | The caller that fails to forward preconditions is refuted |
| [`frame.cpp`](examples/05-contract/frame.cpp) / [`frame.proof`](examples/05-contract/frame.proof) | Frame condition | Shows that knowledge about unmodified storage is preserved |
| [`frame_range.cpp`](examples/05-contract/frame_range.cpp) / [`frame_range.proof`](examples/05-contract/frame_range.proof) | A narrowed frame | Values outside the written range stay known across the call |
| [`side_effect.cpp`](examples/05-contract/side_effect.cpp) / [`side_effect.proof`](examples/05-contract/side_effect.proof) | Callee side effects | Global values are not relied on across a call without a contract |
| [`contradiction.cpp`](examples/05-contract/contradiction.cpp) / [`contradiction.proof`](examples/05-contract/contradiction.proof) | A precondition that contradicts itself | Writing conditions that cannot hold at once is reported as a gap: nothing about that function has been established |
| [`input_validation.cpp`](examples/05-contract/input_validation.cpp) / [`input_validation.proof`](examples/05-contract/input_validation.proof) | External input | Points out missing validation and makes the trust boundary explicit |

### 06-concurrency

| Example | Subject | Result |
|---------|---------|--------|
| [`mutex.cpp`](examples/06-concurrency/mutex.cpp) | Locks | Forgotten release, double acquisition, stray release, cycle in the order |
| [`data_race.cpp`](examples/06-concurrency/data_race.cpp) | Shared data | Whether a `guarded_by` variable is touched without its lock |
| [`class_locks.cpp`](examples/06-concurrency/class_locks.cpp) | Locks in a class | A member guarded by a lock, an order with a call in between, two objects of the same class |
| [`thread_lifetime.cpp`](examples/06-concurrency/thread_lifetime.cpp) | Thread lifetime | A local handed to a detached thread is refuted; joining, and static storage, are proved |
| [`unique_lock.cpp`](examples/06-concurrency/unique_lock.cpp) | Tagged construction | A lock merely constructed with `defer_lock` is not mistaken for one held |
| [`recursive.cpp`](examples/06-concurrency/recursive.cpp) | Recursive mutexes | Balances the levels, distinct from acquiring a plain mutex twice |

### 07-resource

| Example | Subject | Result |
|---------|---------|--------|
| [`heap.cpp`](examples/07-resource/heap.cpp) | Storage | Detects forgotten releases, double frees and access after the release |
| [`thread_and_file.cpp`](examples/07-resource/thread_and_file.cpp) | Threads and files | A missing join and a missing fclose, through the same mechanism as storage |
| [`unique.cpp`](examples/07-resource/unique.cpp) | The value a `unique_ptr` holds, and handing ownership over | The value handed to `make_unique` is remembered; a move assignment takes over what the other held, so no stale value survives. Dereferencing after `reset()` emptied it is refuted, while `reset(q)` with a pointer that is not null proves |

### 08-stdlib

| Example | Subject | Result |
|---------|---------|--------|
| [`lock_guard.cpp`](examples/08-stdlib/lock_guard.cpp) | `std::mutex` and RAII | Hand-written `lock` / `unlock` leaks on one path; `lock_guard` does not |
| [`new_delete.cpp`](examples/08-stdlib/new_delete.cpp) | `new` and `delete` | Detects forgotten releases, double deletes and access after the release |

### 09-optional

| Example | Subject | Result |
|---------|---------|--------|
| [`optional.cpp`](examples/09-optional/optional.cpp) | Whether a value is held | Detects a missing check, and a check the wrong way round |
| [`construct.cpp`](examples/09-optional/construct.cpp) / [`construct.proof`](examples/09-optional/construct.proof) | Operations that change the state | Follows construction from a value, assignment and `reset` |
| [`expected.cpp`](examples/09-optional/expected.cpp) / [`expected.proof`](examples/09-optional/expected.proof) | Observing a `std::expected` | Calling `error()` on the branch that holds a value breaks the precondition; checking first is proved |

### 10-container

| Example | Subject | Result |
|---------|---------|--------|
| [`vector.cpp`](examples/10-container/vector.cpp) | Subscripting and empty sequences | Detects a missing check, an empty sequence and an off-by-one boundary; proves the form guarded by `empty()` |

### 11-recursion

| Example | Subject | Result |
|---------|---------|--------|
| [`factorial.cpp`](examples/11-recursion/factorial.cpp) / [`factorial.proof`](examples/11-recursion/factorial.proof) | Recursion depth | Detects a measure that does not fall, and one that breaks the lower bound |

### 20-starvation

| Example | Subject | Result |
|---------|---------|--------|
| [`holding.cpp`](examples/20-starvation/holding.cpp) / [`holding.proof`](examples/20-starvation/holding.proof) | Waiting under a lock | Catches sleeping, I/O and unbounded loops; the form that moves them outside is proved |

### 26-invariant

| Example | What it is | Result |
|---------|-----------|--------|
| [`buffer.cpp`](examples/26-invariant/buffer.cpp) / [`buffer.proof`](examples/26-invariant/buffer.proof) | A type invariant | The invariant gives the size of data, so `at` is proved free of an out-of-range access. A shrink that forgets to trim len is refuted at the exit |

### 25-move

| Example | What it is | Result |
|---------|-----------|--------|
| [`after_move.cpp`](examples/25-move/after_move.cpp) | Using the source of a move | A user type is reported as a gap -- the value is unspecified -- while dereferencing a unique_ptr is refuted as undefined |

### 24-quantifier

| Example | What it is | Result |
|---------|-----------|--------|
| [`forall.cpp`](examples/24-quantifier/forall.cpp) / [`forall.proof`](examples/24-quantifier/forall.proof) | Quantifiers | Proves, along with termination, that every element of a filled array holds that value. A version writing only every other element fails its invariant |

### 23-assert

| Example | What it is | Result |
|---------|-----------|--------|
| [`scaffold.cpp`](examples/23-assert/scaffold.cpp) | Scaffolding for a proof | A path where an assertion in the middle fails is reported at that point. proof_assume is assumed and recorded in the report |

### 21-oldvalue

| Example | What it is | Result |
|---------|-----------|--------|
| [`relative.cpp`](examples/21-oldvalue/relative.cpp) / [`relative.proof`](examples/21-oldvalue/relative.proof) | Relative postconditions | `old` names the value at entry, proving an increment, an accumulation and a swap. A swap that reads after it writes is refuted |

### 22-names

| Example | What it is | Result |
|---------|-----------|--------|
| [`overloads.cpp`](examples/22-names/overloads.cpp) / [`overloads.proof`](examples/22-names/overloads.proof) | Namespaces, classes, const, overloads | Arity, argument type and const qualification tell same-named functions apart |

### 19-switch

| Example | Subject | Result |
|---------|---------|--------|
| [`dispatch.cpp`](examples/19-switch/dispatch.cpp) / [`dispatch.proof`](examples/19-switch/dispatch.proof) | Branching and fallthrough | Keeps the path where no case matches, and follows a case without a break into the next |

### 18-cmemory

| Example | Subject | Result |
|---------|---------|--------|
| [`memcpy.cpp`](examples/18-cmemory/memcpy.cpp) / [`memcpy.proof`](examples/18-cmemory/memcpy.proof) | Overlapping regions | Overlapping ranges given to memcpy are refuted; memmove and ranges far enough apart are proved |
| [`malloc.cpp`](examples/18-cmemory/malloc.cpp) / [`malloc.proof`](examples/18-cmemory/malloc.proof) | Returning null | Catches unchecked use, a leak on one path, and release with `delete` |
| [`memset.cpp`](examples/18-cmemory/memset.cpp) | Whether the length fits in the region | The region's byte size is the element size, padding included, times the count. Without the size of a class or struct, what fits is reported as out of bounds. The body of a CIR struct omits padding, which is recovered with the alignment rules |

### 17-buffer

| Example | Subject | Result |
|---------|---------|--------|
| [`bounds.cpp`](examples/17-buffer/bounds.cpp) / [`bounds.proof`](examples/17-buffer/bounds.proof) | Bounds | Subscript range and off-by-one, against a declared `size` |

### 16-struct

| Example | Subject | Result |
|---------|---------|--------|
| [`member.cpp`](examples/16-struct/member.cpp) / [`member.proof`](examples/16-struct/member.proof) | Member-by-member tracking | Catches a partly initialised struct, and returning a pointer to a member |

### 15-exception

| Example | Subject | Result |
|---------|---------|--------|
| [`noexcept.cpp`](examples/15-exception/noexcept.cpp) / [`noexcept.proof`](examples/15-exception/noexcept.proof) | Exception propagation | Catches paths where `value()` or `at()` throws out of a function declared not to throw. The body of a catch clause is verified too, from the state at the throw: a division by zero there is refuted, and so is a resource acquired in the try and released only after it |
| [`catch_all.cpp`](examples/15-exception/catch_all.cpp) | `catch (...)` versus a catch listing types | `catch (...)` catches whatever arrives, so it can be said that nothing leaves through it. A catch listing types is certain where the type matches what is thrown; caught by a base class it is certain under public single non-virtual inheritance, whose base is followed through the type info; private, virtual and multiple inheritance are not followed and are reported as unchecked. Which handler applies is not looked at, so every handler is executed and the path of one that does not apply is required as well. Even where the destination is certain the handler's body is executed, so a rethrow such as `catch (...) { throw; }` is caught |

### 14-float

| Example | Subject | Result |
|---------|---------|--------|
| [`nan.cpp`](examples/14-float/nan.cpp) / [`nan.proof`](examples/14-float/nan.proof) | NaN and infinity | Catches 0 / 0 and ∞ − ∞; narrowing the inputs proves the result is not a NaN. A `long double` is handled the same way |
| [`to_int.cpp`](examples/14-float/to_int.cpp) / [`to_int.proof`](examples/14-float/to_int.proof) | Conversion to an integer | Catches NaN, infinity and out-of-range; the guarded form is proved |

### 13-invalidation

| Example | Subject | Result |
|---------|---------|--------|
| [`reference.cpp`](examples/13-invalidation/reference.cpp) / [`reference.proof`](examples/13-invalidation/reference.proof) | Reference validity | Catches a reference used across a modification of the sequence |
| [`iterator.cpp`](examples/13-invalidation/iterator.cpp) | Iterator validity | Dereference through the wrapper, and reassignment carrying the origin over |
| [`across_functions.cpp`](examples/13-invalidation/across_functions.cpp) | Across a call | Effects read off a body with no contract: invalidation, ownership, the kind of allocation |
| [`escaping.cpp`](examples/13-invalidation/escaping.cpp) | A local's address | Returned, stored in a global or member, or stored by a callee |

### 12-undefined

| Example | Subject | Result |
|---------|---------|--------|
| [`patterns.cpp`](examples/12-undefined/patterns.cpp) | Undefined behaviour, a catalogue | Integer arithmetic, storage, pointers and lifetime, dynamic storage and control flow, caught in one file |

### 27-inference

| Example | Subject | Result |
|---------|---------|--------|
| [`effects.cpp`](examples/27-inference/effects.cpp) / [`effects.proof`](examples/27-inference/effects.proof) | Effects read off a body | A body read to the end, one that is not, and an effect that happens on one branch only |

### 28-translation-unit

| Example | Subject | Result |
|---------|---------|--------|
| [`shape.hpp`](examples/28-translation-unit/shape.hpp) / [`shape.cpp`](examples/28-translation-unit/shape.cpp) / [`caller.cpp`](examples/28-translation-unit/caller.cpp) | A contract on a header's declaration | One contract serves the definition and every caller |
| [`caller_via_spec.cpp`](examples/28-translation-unit/caller_via_spec.cpp) / [`library.proof`](examples/28-translation-unit/library.proof) | A contract file passed with `-s` | The contract of a function whose body is elsewhere, used as an assumption |

### 29-class

| Example | Subject | Result |
|---------|---------|--------|
| [`stack.hpp`](examples/29-class/stack.hpp) / [`stack.cpp`](examples/29-class/stack.cpp) / [`stack.proof`](examples/29-class/stack.proof) | A fixed-capacity stack | A declared member layout, a constructor's contract, a type invariant. Pushing without checking the capacity is a counterexample |
| [`stack.proof`](examples/29-class/stack.proof) | Where a type invariant does not apply | Where the invariant of an object from outside is assumed, a pointer member whose target is not tracked cannot be referred to by name, and the clause is reported as not applied. Dropped silently, the writer would go on believing it holds |

### 30-units

| Example | Subject | Result |
|---------|---------|--------|
| [`milliseconds.cpp`](examples/30-units/milliseconds.cpp) / [`milliseconds.proof`](examples/30-units/milliseconds.proof) | Seconds and milliseconds | A conversion that forgets the factor fails its postcondition; handing over seconds fails the callee's precondition |

### 31-ringbuffer

| Example | Subject | Result |
|---------|---------|--------|
| [`ring.cpp`](examples/31-ringbuffer/ring.cpp) / [`ring.proof`](examples/31-ringbuffer/ring.proof) | A wrap-around write | Forgetting to wrap writes past the region |

### 32-search

| Example | Subject | Result |
|---------|---------|--------|
| [`binary_search.cpp`](examples/32-search/binary_search.cpp) / [`binary_search.proof`](examples/32-search/binary_search.proof) | A binary search | Proved to read nothing out of range and to terminate. An interval that does not narrow fails the measure |

### 33-state

| Example | Subject | Result |
|---------|---------|--------|
| [`transition.cpp`](examples/33-state/transition.cpp) / [`transition.proof`](examples/33-state/transition.proof) | A state transition | Proved to stay inside the reachable states and never to leave the terminal one |

### 34-raii

| Example | Subject | Result |
|---------|---------|--------|
| [`guard.cpp`](examples/34-raii/guard.cpp) | A guard holding a file | `owns` and `frees(owned)` prove it is released on every path; closing by hand leaks on the early return. The bodies of the destructors are verified too: the one that forgets leaks, and the one that releases twice is a double release. A class with no release declared anywhere is raised as a note |

### 37-ghost

| Example | Subject | Result |
|---------|---------|--------|
| [`summation.cpp`](examples/37-ghost/summation.cpp) | The sum from 0 to n | The recurrence is given as axioms, a lemma proves by induction that it equals the closed form, and a loop invariant uses both. The off-by-one version refutes the invariant |

### 36-template

| Example | Subject | Result |
|---------|---------|--------|
| [`generic.cpp`](examples/36-template/generic.cpp) | A function template and a class template | One contract for `twice` covers the int and the long instantiation. An explicit instantiation verifies the whole API of `Ring<int, 4>`. Pushing without checking goes out of range on the fifth one |

### 46-aliasing

| Example | What it covers | What happens |
|---|---|---|
| [`punning.cpp`](examples/46-aliasing/punning.cpp) | [basic.lval]/11 | Reading or writing an object that is a `float` as an `int` is refuted. Access through the same type differing only in signedness, and copying the bits with `memcpy`, go through. Viewing an object as bytes stays inside `sizeof`, and which bits a byte is stays settled even with a symbolic subscript |

### 45-ctor

| Example | What it covers | What happens |
|---|---|---|
| [`forgot.cpp`](examples/45-ctor/forgot.cpp) | A forgotten member | A member the constructor did not write is left uninitialised. Reading it directly and reading it inside a member function are both refuted; a constructor that writes both, and an assignment after construction, raise nothing |

### 44-funcptr

| Example | What it covers | What happens |
|---|---|---|
| [`dispatch.cpp`](examples/44-funcptr/dispatch.cpp) | A call whose target sits in a variable | A local, a member of a struct or a target chosen by a condition are all summarised by the contract of what is pointed at, and so is a pointer to member function. A call through a null function pointer is refuted |

### 43-goto

| Example | What it covers | What happens |
|---|---|---|
| [`jump.cpp`](examples/43-goto/jump.cpp) | `goto` and labels | A loop written with a backward `goto` is proved from the invariant and the measure put on its label. The cleanup idiom is shown free of leaks and double releases with no contract at all; the version that mistakes its target and the one that jumps over an assignment are each refuted |

### 90-ordering

| Example | What it is | What it shows |
|---|---|---|
| [`violating.cpp`](examples/90-ordering/violating.cpp) | A comparator that fails the requirement | A comparator whose answer changes from call to call still compiles, a concept constraining syntax alone. Assuming the axioms then yields a false proof -- and did: the function returns `true` when run, while the verifier proved it always false. With the body in the same translation unit, a write to storage the function did not allocate is visible, and the axioms are not assumed. A law can also be broken with no state at all -- `return true;` breaks irreflexivity -- so a body returning a constant without reading its arguments is caught too. For a comparator whose body is out of view, the axioms remain an assumption |
| [`equivalence.cpp`](examples/90-ordering/equivalence.cpp) | The three laws of an equivalence relation | Reflexivity, symmetry and transitivity, each exercised on its own: drop one from the table and exactly one function stops proving. [`tools/unused_laws.py`](tools/unused_laws.py) counts the laws no example needs -- asymmetry was among them, since the three the standard names (irreflexivity, transitivity, transitivity of incomparability) already imply it |
| [`comparator.cpp`](examples/90-ordering/comparator.cpp) | Assuming a strict weak ordering | A C++ concept constrains syntax only: `std::strict_weak_order` says no more than that a call returning `bool` is possible, while being a strict weak ordering is a precondition stated in the standard's prose ([concept.strictweakorder]). So the concept's name, which survives in the mangled name, is looked up in a table of what the standard requires; the comparator's call operator becomes an uninterpreted function, and irreflexivity, asymmetry, transitivity and transitivity of incomparability are assumed of it -- assumed of the caller, not proved. **When the body is in this translation unit the axioms are not assumed at all**: assuming them produced three false proofs, and the shapes that break a law cannot be enumerated syntactically (state held in `++calls`, a plain `return true;`, and `return a <= b;` -- for the last two what separates them from `<` is meaning rather than syntax). Only for a comparator whose body is out of view is the assumption made, reported as `[仮定]` with its place in the standard. Proving the laws from the body is the right shape, step 3 of [future work](#future-work-proving-the-template-itself-a-separate-repository) |

### 89-concept

| Example | What it is | What it shows |
|---|---|---|
| [`constrained.cpp`](examples/89-concept/constrained.cpp) | Concepts, requires clauses and a fold expression | A constrained template carries its constraint in the mangled name -- `Tk5Small` in `_Z5twiceITk5SmalliET_S0_`, everything from `Q` in `_Z9negate_itIiQsr3stdE8integralIT_EES0_S0_`. A reader that does not know them cannot spell the name back, and the contract never lands. A constraint does not change how a type is named, so it is skipped and the spelling stays `twice<int>`. A fold expression is proved in its instantiated body too |

### 88-lambda

| Example | What it is | What it shows |
|---|---|---|
| [`capture.cpp`](examples/88-lambda/capture.cpp) | The return value of a lambda | From a lambda's body only the effect is read -- where it wrote -- never what the return value becomes. Without a contract the return value is an arbitrary one. The hint prints the mangled name that denotes the lambda (`fn _ZZ11uses_resultiENK3$_0clEi (self : closure, ...)`), ready to copy. A captured value is named as `self.x`, and a write made through a lambda is covered by `modifies`. How such a contract is written is shown in [54-lambda](#54-lambda) |

### 87-correct

| Example | What it covers | What happens |
|---|---|---|
| [`uses.cpp`](examples/87-correct/uses.cpp) | The ordinary correct forms | Counting the table's entries with a passing and a failing example each showed forty with only failing ones, where a false counterexample is invisible -- as happened with `iter_swap`, whose whole point is swapping across two sequences. Here a counterexample is the failure, the reverse of the detection examples |

### 86-hint

| Example | What it covers | What happens |
|---|---|---|
| [`range_for.cpp`](examples/86-hint/range_for.cpp) | Walking by subscript versus a range-based for | Element values can be bounded with `elem v j`, but what an iterator yields is not tied to them, the position not being followed. Written with a subscript they are tied and total correctness comes out. Both are safe, but the range-based form cannot rule out overflow, and the output alone does not say why, so a hint is printed when it fails |

### 85-defaults

| Example | What it covers | What happens |
|---|---|---|
| [`members.cpp`](examples/85-defaults/members.cpp) | `p.a` after `struct Plain { int a = 1; };` | Construction is a separate function, and what is read off it is the effect -- which storage was written -- and not the value written. That errs on the safe side, so it is no lie, but a struct with default values says nothing on its own. A contract on the construction makes it usable from there on, as does putting the values in by hand |

### 84-notation

| Example | What it covers | What happens |
|---|---|---|
| [`constructs.cpp`](examples/84-notation/constructs.cpp) | `≥`, `λ`, `predicate`, `nul`, `owned` | Counting the constructs of the specification language showed these five had never been written. A construct that can be written and is never tried can break unnoticed, the same as with the contract clauses. A predicate is callable from inside a quantifier and from a loop invariant, and `λ r. …` names the same thing as `result` |

### 83-filesystem

| Example | What it covers | What happens |
|---|---|---|
| [`entries.cpp`](examples/83-filesystem/entries.cpp) | Dereferencing, constructing and comparing a `directory_iterator` | It does not apply to one at the end ([fs.dir.itr.members], Preconditions). A default-constructed one is at the end, and one made from a path is not known either way, an empty directory putting it at the end. libc++ places filesystem under `std::__fs::filesystem`, so the spelling differs from the other types |

### 82-regex

| Example | What it covers | What happens |
|---|---|---|
| [`ready.cpp`](examples/82-regex/ready.cpp) | `str` and `ready` on `match_results`, `regex_search` | Taking a result out requires having matched first ([re.results.acc], Preconditions: `ready() == true`). A default-constructed one is not ready, and calling `str` on it is undefined. It becomes ready even when nothing is found, so after a match the result may be taken. "regex mostly throws, so there is no undefined behaviour" was an assumption; trying it turned this up |

### 81-flat

| Example | What it covers | What happens |
|---|---|---|
| [`keys.cpp`](examples/81-flat/keys.cpp) | `at`, `contains` and `insert_or_assign` on a `flat_map` | However they are laid out, whether a key is held and how `at` throws are the same as for `std::map` ([flat.map.defn]), so adding the spelling to the associative entries is enough to read it as well as a `map`. `inplace_vector` and `mdspan` are left out: libc++ does not have the former yet, and the verifier has no way to express a multi-dimensional range for the latter, where an empty contract would be counted as covered |

### 80-callable

| Example | What it covers | What happens |
|---|---|---|
| [`empty.cpp`](examples/80-callable/empty.cpp) | Calling a `function`, its `operator bool`, its construction | Calling an empty one throws `bad_function_call` ([func.wrap.func.inv]). It is not undefined, so the call itself is not objected to; only a call from a function declared not to throw is reported, as an exception leaving it. It is treated like `at(n)`, `map::at` and `bitset::test` |

### 79-valarray

| Example | What it covers | What happens |
|---|---|---|
| [`index.cpp`](examples/79-valarray/index.cpp) | `valarray::operator[]` and `size`, `initializer_list::size` | An index out of range is undefined ([valarray.access]). The size comes from the constructor's argument and shows up in a contract as `size this`. A `std::initializer_list` may be empty, but `begin()` returns a raw pointer, so `*begin()` on an empty one cannot be caught (the same reason as in 78-found) |

### 78-found

| Example | What it covers | What happens |
|---|---|---|
| [`past_end.cpp`](examples/78-found/past_end.cpp) | Dereferencing the result of `std::find` unchecked | Passed container iterators it is caught: what comes back carries a flag saying it is not known to be at the end, which `operator*` reads as a precondition. Passed raw pointers it is not: dereferencing is a plain load rather than a call to `operator*`, so there is nowhere to read the flag. The verdict comes out as proved, so a note says that the end may be returned and that the result, being a raw pointer, cannot be looked at where it is dereferenced. It is kept as an example of passing not meaning safe |

### 77-bitset

| Example | What it covers | What happens |
|---|---|---|
| [`index.cpp`](examples/77-bitset/index.cpp) | `bitset::operator[]`, `test` | An index out of range is undefined ([bitset.members]). The size is written in the type, so it is read the same way as for `std::array<T, N>` and shows up in a contract as `size this`. `test(pos)` throws `out_of_range` out of range and so is not undefined. Counting contract entries per commonly used type is what showed that `bitset` had none |

### 76-reach

| Example | What it covers | What happens |
|---|---|---|
| [`counted.cpp`](examples/76-reach/counted.cpp) | `fill_n`, `copy_n`, `generate_n`, `uninitialized_fill_n` | Operations whose range comes from a count rather than a terminator. Writing that it fits as a precondition makes every call passing a pointer of unknown size fail. A clause only the table can carry, `counted_range`, checks it where the size is known and reports it as unchecked where it is not; writing `size p` in the contract makes it checkable |
| [`allocation.cpp`](examples/76-reach/allocation.cpp) | `new (nothrow)`, `new[] (nothrow)`, `allocate_shared`, `strdup` | Allocation that does not throw returns null instead, moving the duty to check onto the caller. Reaching it showed `allocate_shared`'s pattern spelled `20allocate_shared`; the name is 15 characters long, so it had never applied |
| [`locks.cpp`](examples/76-reach/locks.cpp) | `lock_guard` with `adopt_lock`, `unique_lock::unlock`, `shared_mutex::lock_shared` | Reaching these made the verifier fall over with a z3 exception. The precondition for `adopt_lock` read `held this`, and `held` is the value an optional holds, a number. A lock being held is written `locked`. A unit test now watches that no number sits where a truth value belongs |
| [`containers.cpp`](examples/76-reach/containers.cpp) | `deque::pop_front`, `vector::reserve` and `data`, `string_view::remove_prefix` and `remove_suffix`, `variant::index`, `memset` | Contracts in the table that no example reached. A contract nothing reaches can break unnoticed. Removing from an empty `deque`, using the pointer `data` returned after growing, and removing a longer prefix than there is are all refuted. Reaching `memset` showed that the table's entry for it never arrives, ClangIR lowering it to `cir.libc.memset`; that built-in handling looked only at where the write starts, so `memset(a, 0, 100)` went through on an eight-byte array. A length check was added and the unreachable entry removed |

### 75-optional

| Example | What it covers | What happens |
|---|---|---|
| [`holding.cpp`](examples/75-optional/holding.cpp) | `operator*`, `operator->` and `emplace` on `optional`, `nullopt`, `make_optional` | Dereferencing an empty one is undefined. Made with `nullopt`, or after `reset`, it is empty; filled by `emplace` or `make_optional` it holds. Reaching it turned up two stacked mistakes in `make_optional`: the pattern did not match libc++'s spelling (`std::__1::make_optional`), and the clause was `sets { engaged }`, which raises the flag on `this`. This function has no `this`, so `sets_result` is what belongs. Never having applied, the mix-up had never surfaced |

### 74-smartptr

| Example | What it covers | What happens |
|---|---|---|
| [`holding.cpp`](examples/74-smartptr/holding.cpp) | `operator*`, `operator bool` and `get` on `shared_ptr` and `unique_ptr`, default construction, `make_shared` | Default-constructed it is empty and dereferencing is undefined; made with `make_shared` it holds. Checking `operator bool`, or the result of `get`, shows it to be safe. `get` carries `may_return_null`, so dereferencing it unchecked is refuted |

### 73-future

| Example | What it covers | What happens |
|---|---|---|
| [`once.cpp`](examples/73-future/once.cpp) | `future::get`, `valid`, `wait`, `promise::get_future`, `async` | `get` takes the shared state away, so a second call is undefined. Checking `valid()` shows both paths to be safe. Every one of these had a contract in the table that no example reached. While reaching them, contracts were written for a `promise`'s construction, `set_value` and destruction as well, without which the caller gets a note |

### 72-guard

| Example | What it covers | What happens |
|---|---|---|
| [`waiting.cpp`](examples/72-guard/waiting.cpp) | `condition_variable::wait` and `std::atomic` | Both had contracts in the table that no example reached. Waiting while holding only that lock is right, and waiting while holding another is reported. That a non-atomic member beside an atomic one does not slip by is watched too |
| [`std_mutex.cpp`](examples/72-guard/std_mutex.cpp) | `guarded_by` with a `std::mutex` | `guarded_by` worked with a Mutex that was only declared but not with a `std::mutex`, where an access was reported as a race even while the lock was held: useless in the form anyone would write. The cause was a difference in spelling, the name for the first member being `this.m` when something touches inside it and `this+0` when nothing does. A `std::mutex` is the former and a declared-only Mutex the latter, and only one was looked at |

### 71-mutual

| Example | What it covers | What happens |
|---|---|---|
| [`recursion.cpp`](examples/71-mutual/recursion.cpp) | Termination of functions that call each other | A function that calls itself gets total correctness by comparing the measure at the way in with the measure at the call. Where two call each other, neither has a call to itself, so there is nowhere to compare. It is not called terminating (the verdict stays partial), but for a long time nothing was said about the `decreases` having been written, leaving the writer believing termination was proved. Now the absence of anywhere to look is reported |

### 70-clause

| Example | What it covers | What happens |
|---|---|---|
| [`library.cpp`](examples/70-clause/library.cpp) | Contracts no example reached | Looking entry by entry, some clauses only the library's table can carry were still unreached (`lower_bound` and `try_lock_shared`). A contract nothing reaches can break unnoticed. They are reached here, watching that an unchecked dereference and an unchecked release are both refuted |
| [`registry.cpp`](examples/70-clause/registry.cpp) | `inserts`, `removes`, `same_range` | Per-key insertion and removal apply to one's own type, precisely enough that putting another key in does not make this one held. `same_range` said nothing unless the iterators came from a container; for arrays made inside the same function, whether they are the same sequence and in which order can be seen, and now is. A pointer passed as an argument still says nothing, the caller perhaps pointing into the same array |
| [`state.cpp`](examples/70-clause/state.cpp) | `sets`, `clears`, `returns`, `counts`, `sets_result`, `clears_result` | The same machinery applies to one's own type: raising, lowering and reading a flag take effect in turn, and the state of a handle nothing was done to stays unknown |
| [`ownership.cpp`](examples/70-clause/ownership.cpp) | `owns`, `invalidates`, `derives`, `assume` | `assume` is a premise taken without checking, and it is not checked at the call site either. In silence there is no way to see what a proof stands on, so it is now printed as a premise taken without verification and kept in the artifact (`assumptions`) and in `--recheck` |
| [`memory.cpp`](examples/70-clause/memory.cpp) | `allocates`, `frees`, `may_return_null` | Two more turned up here. A function that only releases what it was given could not be proved however it was written: merely not knowing how it was allocated produced a counterexample reading "allocated as [single] but released as [single]", the same kind on both sides. The other: writing `frees { p }` by hand duplicated the effect read off the body, so the caller saw a double free. A person writes the name (`p`) while the inference says the position (`arg0`), so the two were not seen as the same |
| [`resource.cpp`](examples/70-clause/resource.cpp) | `acquires`, `releases`, `blocking` | Clauses the standard library's table uses that no example wrote as a hand-written contract. A clause that can be written and is never tried can break unnoticed, and this one had: a function's own resource clauses were resolved without its argument values, so `acquires { m }` and `acquires { arg0 }` alike were dropped in silence. Having declared it, the function was still reported as not giving the lock back, leaving a clause that only worked on a global |

### 69-adaptor

| Example | What it covers | What happens |
|---|---|---|
| [`empty.cpp`](examples/69-adaptor/empty.cpp) | An empty `stack`, `queue` or `priority_queue` | `top`, `front`, `back` and `pop` on an empty adaptor are undefined ([stack.defn], [queue.defn]). An adaptor is a different type from the container inside it, so it needs its own contracts. While adding this category a false proof turned up: `size p ≡ 7` was provable for any `priority_queue`, because the padding at the end of the record (`pad !cir.array<!u8i x 7>`) was read as the element count |

### 68-list

| Example | What it covers | What happens |
|---|---|---|
| [`front.cpp`](examples/68-list/front.cpp) | `front` and `back` on an empty sequence | Undefined ([sequence.reqmts]). `vector` and `deque` had the contract while `list` and `forward_list` did not, so `front()` on a possibly empty list went through. Laying the types out against the operations is what showed it |

### 67-iterator

| Example | What it covers | What happens |
|---|---|---|
| [`past_end.cpp`](examples/67-iterator/past_end.cpp) | After `++it` | Moving on from the last element reaches the end. Asserting that a moved iterator is not past the end let `++it` on a one-element sequence be dereferenced; where it lands is now unknown, and the guard `it != v.end()` is what establishes that it is not past the end. The guarded shape goes through as before |

### 66-sum

| Example | What it covers | What happens |
|---|---|---|
| [`bounded.cpp`](examples/66-sum/bounded.cpp) | `s += v[i]` | Bounding the values with a quantifier and holding the running total down by the index proves it, termination included. A constant bound on the total leaves a path where the last step crosses it and preservation fails |

### 65-byvalue

| Example | What it covers | What happens |
|---|---|---|
| [`arguments.cpp`](examples/65-byvalue/arguments.cpp) | A clause that writes `*arg` | An operation taking an element takes it as `const T&` in a container and by value in a string. A clause written for containers, applied to a string, stops the whole function from being verifiable -- not a lie, but the kind of break that takes the tool away |
| [`containers.cpp`](examples/65-byvalue/containers.cpp) | Every type the contracts match | A clause written for one type that also matches another stops that function from being verifiable. Unlike a false proof it never shows up in a case that should fail, so a broad set of cases that should pass stands guard |

### 64-element

| Example | What it covers | What happens |
|---|---|---|
| [`values.cpp`](examples/64-element/values.cpp) | `elem v j` | With every element bounded by a quantifier, adding elements is proved not to overflow. The values are forgotten when the sequence goes to a function without a contract and when something writes through a reference taken out of it; without that, "every element is still in range after `v[0] = 999999`" could be proved, which was built in and then fixed |

### 63-binding

| Example | What it covers | What happens |
|---|---|---|
| [`pair.cpp`](examples/63-binding/pair.cpp) | `auto [a, b] = p;` | `std::get<0>` and `std::get<1>` are tied to the members of the pair; untied, the values taken out are cut off from them and a range written by the caller has no effect. The range of the elements can be written whether the pair comes by value or by reference, and the sum is proved not to overflow. A binding copies the pair into a temporary before calling `get`, so that copy construction is tied as well; without the range the overflow is a counterexample |

### 62-unreachable

| Example | What it covers | What happens |
|---|---|---|
| [`paths.cpp`](examples/62-unreachable/paths.cpp) | `__builtin_unreachable` | Whether the promise that control does not arrive holds is decided by whether the path to it is satisfiable. Closed by a precondition, or with the branches covering everything, it goes through; left open, it is refuted |

### 61-const

| Example | What it covers | What happens |
|---|---|---|
| [`write.cpp`](examples/61-const/write.cpp) | Behind a `const_cast` | Casting the constness away does not help: if the object was declared const, writing to it is undefined ([dcl.type.cv]/4). Both a global and a local are caught, a local letting through only the one initialisation that follows its declaration |

### 60-effect

| Example | What it covers | What happens |
|---|---|---|
| [`clauses.cpp`](examples/60-effect/clauses.cpp) | `clears` / `copies` / `swaps` / `removes` | What the verifier knows about the standard library can be written for one's own types, and the caller uses the result without looking inside. These sit beside `modifies`: the effects are applied after its forgetting, so `modifies { b }` no longer undoes the `clears { engaged }` of the same contract |
| [`ignored.cpp`](examples/60-effect/ignored.cpp) | A clause that did not apply | A misspelt clause is not dropped in silence: what failed to apply is reported with the reason. One that takes a single name for a state (`sets`, `clears`, `returns`, `counts`, `swaps`, `copies`) is rejected at load time, with its line, when given a condition instead; `inserts` and `removes` take an expression for the key, which the shape alone cannot settle, so those are reported where they are applied |

### 59-unknown

| Example | What it covers | What happens |
|---|---|---|
| [`member.cpp`](examples/59-unknown/member.cpp) | A guard against false proofs | Four functions over the members of a by-value struct, each of which should fail to prove: asserting an unknown integer, taking two separate unknowns as equal, writing through an unknown pointer, and reading through one to assert the value. It was broken once -- handing an unknown pointer a target amounted to saying it is not null, and the last two went through |
| [`container.cpp`](examples/59-unknown/container.cpp) | A guard against tying too much | Four checks that tying the sizes of containers through assignment and copy construction did not tie more than it should: adding after a copy, taking two unrelated ones as equal, claiming the old size after clearing, and adding after an assignment |
| [`optional.cpp`](examples/59-unknown/optional.cpp) | A guard against knowing too much | Four checks that tracking what an optional holds did not go further than it should: the first value after two assignments, the old value after a swap, holding something after clearing, and the contents of one received as a parameter |
| [`assoc.cpp`](examples/59-unknown/assoc.cpp) | A guard on which keys are held | Three checks that connecting the `contains` of a contract to the one in the body did not connect more than it should: a map received holding the key, one key implying another, and the key surviving an erase |
| [`lock.cpp`](examples/59-unknown/lock.cpp) | A guard on the state of a lock | Three checks that connecting the `locked` of a contract to the `lock` and `unlock` of the body did not connect more than it should: held after releasing, released after taking, and `try_lock` always succeeding |
| [`extent.cpp`](examples/59-unknown/extent.cpp) | Reading a count off a type | A count the type writes, as `std::array<T, N>` does, may be used. Picking one out of the spelling of a type that writes none is a false proof: a record's padding (`pad !cir.array<!u8i x 7>`) and an internal array the size of the capacity are not element counts |
| [`pointer.cpp`](examples/59-unknown/pointer.cpp) | A guard against asserting that something is held | A contract raising "holds something" permits a dereference from that moment on. A `unique_ptr` built from null and an `optional` taken as given are on the other side |

### 58-parser

| Example | What it covers | What happens |
|---|---|---|
| [`record.cpp`](examples/58-parser/record.cpp) | Checking the bounds, and overflow | The "read a length, then advance that far" shape. The version that checks what is left is proved totally correct, termination included; the one that does not is refuted three ways -- a pointer past the array, an out-of-range access and a signed overflow. Reading a decimal number is the same: only the version that compares against the limit before writing `total * 10 + d` goes through |

### 57-literal

| Example | What it covers | What happens |
|---|---|---|
| [`bytes.cpp`](examples/57-literal/bytes.cpp) | The initialiser of a constant, and the length of a string | The contents of a literal are put into its storage, so the value of each byte and where the NUL terminator sits can be stated; so can the value of `strlen`, which goes unknown once the terminator is written over. An array of numbers is the same |

### 56-ctor-spec

| Example | What it covers | What happens |
|---|---|---|
| [`box.cpp`](examples/56-ctor-spec/box.cpp) | Contracts for the special members | A constructor is spelled `Box::Box`, a destructor `Box::~Box`, a conversion operator `Box::operator int`. A postcondition on the constructor carries the state just after construction to the caller |

### 55-operator

| Example | What it covers | What happens |
|---|---|---|
| [`user_defined.cpp`](examples/55-operator/user_defined.cpp) | A contract for an operator | An operator is just a function, so a contract on it is usable from the call site. It is spelled `operator+`, or `app::operator+` inside a namespace |

### 54-lambda

| Example | What it covers | What happens |
|---|---|---|
| [`closure.cpp`](examples/54-lambda/closure.cpp) | A contract for a lambda | A call to a lambda is handled like a call to any function with no contract, so saying anything about its result means giving the lambda a contract too. It has no name, so it is named by its mangled symbol, with the closure declared as the first argument. What was captured by reference shows up as a pointer inside the closure, named as `*(self.name)`, so writing to it can be stated in a contract |

### 53-reference

| Example | What it covers | What happens |
|---|---|---|
| [`swap.cpp`](examples/53-reference/swap.cpp) | How the name of a reference reads | A parameter of type `int&` denotes the value by name alone (`*a` reads the same), so an exchange is written `a ≡ old b`; written without saving first it is refuted. A reference to a class stays a place, for use as in `size v` |

### 52-vacuous

| Example | What it covers | What happens |
|---|---|---|
| [`traps.cpp`](examples/52-vacuous/traps.cpp) | Forms that quietly say nothing | A chained comparison, negation with conjunction, an implication, a quantified claim and a multiplication are collected and each checked to be refuted. If one proves, that contract says nothing |

### 51-enum

| Example | What it covers | What happens |
|---|---|---|
| [`range.cpp`](examples/51-enum/range.cpp) | The range of values of an enumeration | Putting a value outside the range into an unscoped enum with no fixed underlying type is refuted; checking the range first is proved. The range is not in ClangIR, so it is taken from the abstract syntax tree |

### 50-range

| Example | What it covers | What happens |
|---|---|---|
| [`algorithm.cpp`](examples/50-range/algorithm.cpp) | Whether `[first, last)` is a range | A pair taken from different sequences, and the start and the end the wrong way round, are both refuted; from the same sequence in the right order is proved |

### 49-assoc

| Example | What it covers | What happens |
|---|---|---|
| [`lookup.cpp`](examples/49-assoc/lookup.cpp) | Whether a key is held | Checking with `contains` before `at` proves it does not throw; calling without checking, and calling after an erase, are refuted |

### 48-convert

| Example | What it covers | What happens |
|---|---|---|
| [`parse.cpp`](examples/48-convert/parse.cpp) | A conversion that throws and one that returns null | `std::clamp`, `std::nth_element` and others | `clamp` is undefined when the upper bound is below the lower one ([alg.clamp]/2), so that is a precondition: both a constant mix-up and an unestablished order are caught. `nth_element`, `count_if`, `iota`, `partial_sum` and `adjacent_difference` are checked for taking a pair from one sequence; those taking two pairs, such as `includes`, `set_union` and `merge`, are checked on both, as are the searching `search`, `find_first_of` and `find_end` |
| `std::stoi` and the value form of `any_cast` are refuted inside a function declared not to throw. The pointer form does not throw, but using it without checking the null is refuted |

### 47-view

| Example | What it covers | What happens |
|---|---|---|
| [`slice.cpp`](examples/47-view/slice.cpp) | `substr` and `subspan` | Calling `substr` without checking the range lets an exception leave a function declared not to throw. Slicing a `span` is undefined behaviour rather than an exception, so it is asked as a precondition |

### 42-virtual

| Example | Subject | Result |
|---------|---------|--------|
| [`shape.cpp`](examples/42-virtual/shape.cpp) | Inheriting the base's contract | The caller proves the range of the result from the base's contract alone. The override that keeps the contract goes through; the one returning a negative area is refuted by the postcondition. Under multiple inheritance the second base's contract, and under virtual inheritance the virtual base's contract, reach the override too |

### 41-nonempty

| Example | Subject | Result |
|---------|---------|--------|
| [`head.cpp`](examples/41-nonempty/head.cpp) | Moving a check into the type | `front` and `back` are called with no precondition and hand the element's value back; neither the dereference nor the division checks anything. Building the sequence without checking the length is refuted by the precondition of construction |

### 40-union

| Example | Subject | Result |
|---------|---------|--------|
| [`variant.cpp`](examples/40-union/variant.cpp) | Which member is active | Reading the member that was written, and reading a tagged union according to its tag, are proved. Reading another member -- type punning -- is refuted as a read of an inactive member |
| [`variant_access.cpp`](examples/40-union/variant_access.cpp) | Taking a value out of a `std::variant` | Calling `get` without checking lets an exception leave a function declared not to throw, and so does checking the other alternative; checking before taking is proved |

### 39-bitfield

| Example | Subject | Result |
|---------|---------|--------|
| [`flags.cpp`](examples/39-bitfield/flags.cpp) | Fields of a given width | Proves the range the width allows (`-8 ≤ x ≤ 7` when signed), that a value which fits is read back unchanged, that a neighbouring field sharing the storage unit is untouched, and that a value too wide is truncated |

### 38-dependent

| Example | Subject | Result |
|---------|---------|--------|
| [`dependent.cpp`](examples/38-dependent/dependent.cpp) | Refinement types and a dependent pair | Proved without a line of contract about the library's types. `at`, taking a `fin<4>`, proves its bound with no precondition and hands the element's value back. Putting an unchecked value into a `ranged` is refuted by the precondition of construction |

Tests:

```sh
./tools/check.sh                                    # all three of the below
./tools/check.sh --roundtrip                        # with the certificate sweep (minutes)

./.venv/bin/python -m ruff check cirproof tests tools
./.venv/bin/python -m unittest tests.test_units     # unit tests, no ClangIR needed
./.venv/bin/python -m tests.test_examples           # verify every example
```

The example tests need a clang with ClangIR, which GitHub's CI does not have; only the lint and the unit tests run there, so the example tests are run locally before a push.

The unit tests need no ClangIR. Most breakage comes from the regular expressions that read CIR text and from matching standard library mangled names, both of which take strings as input, so they can be checked without clang. The forms that were actually missed -- nested types, the libstdc++ spelling, the variants of `new` -- are collected there. That this README has no broken link, and that every example directory is listed in both READMEs, is checked there as well. So is that every kind the tool reports has a readable name, and that every clause kind the standard library contracts use is read somewhere: forgetting the first prints the kind's spelling in the report, and a misspelling of the second makes that clause silently ignored. Both were actually hit. So is that every example is referenced by at least one regression test, since an example advertised in the README but never run would quietly rot. So is that no per-cell state has been left out of the paths that drop knowledge (`ForgettingTest`): adding state and forgetting to drop it turns something unproved into something reported as proved, an error actually written three times -- for which keys are held, which member of a union is active, and where a pointer to member function points -- so a new field now has to appear either among the ones that are dropped or among the ones with a stated reason not to be, or the test fails.

## Meaning and limits of the verification

A successful proof means that, for every input satisfying the preconditions,

- no undefined behaviour occurs inside the function, and
- if the function returns, the postconditions hold (partial correctness).

Where verification did not reach, the report says so and the exit status fails, even with no counterexample. A loop that could not be unrolled far enough and the catch clause of a `try` are the two cases. The `--emit-llvm` gate stays shut in that situation as well.

```
  [not verified] one path of `cir.for` does not finish within 8 unrollings.
                 Give an invariant and a measure, or raise unroll
  → not proved in full (verification did not reach everywhere)
```

Termination is proved only for loops that carry a `decreases` clause, and the report changes to total correctness only when every loop in the function has one. If a loop is unrolled with `unroll` instead of being given an invariant or a measure, only that many iterations have been examined, and the report says so.

Calls are replaced by contracts, so the correctness of a callee has to be established by verifying that function itself. When a function without a contract is called, its return value is treated as an arbitrary value and the report notes it.

### What cannot be proved in principle

Some limits do not close by adding tools. They are of a different kind from the things that are merely unimplemented (below), so they are set out separately.

#### Liveness properties

Starvation -- that every thread eventually proceeds -- can be neither proved nor refuted. Its counterexample is an infinite execution in which a thread's turn never comes, and a framework that discharges predicates over finite paths has no way to exhibit one. "Eventually responds" and "eventually finishes" are the same kind of property. Establishing them needs model checking under a fairness assumption (TLA+, SPIN) or a temporal logic verifier: a different tool's job.

Deadlock is tractable where starvation is not because its counterexample is finite. "Waiting on each other" can be written as a snapshot of one moment; "time passes without progress" cannot.

Note also that `std::mutex` carries no fairness guarantee in the standard, so starvation remains possible wherever a mutex is used -- that is the starting point, not a defect. What this verifier looks at is the structure that invites it: waiting while a lock is held, and a loop holding a lock with no bound.

#### Deciding termination automatically

A measure written in `decreases` proves that a loop or a recursion ends, but finding the measure itself cannot be automated: the halting problem is undecidable. Hence the measure is written by hand.

#### Finding the properties to guarantee

What a function guarantees cannot be derived automatically. No procedure decides a non-trivial semantic property of programs for every program (Rice's theorem). Hence contracts and loop invariants are written by hand; what the verifier can do is check that what was written holds.

#### The solver always answering

Non-linear integer arithmetic is undecidable, and problems involving floating point or quantifiers are heavy in general. An undecided result is reported as unknown, never as proved. Raising the budget sometimes helps and sometimes does not.

Measured here, the following forms stop coming out:

- `old` under a quantifier (`∀ j. a[j] ≡ old (a[j]) + 1`). Matching the entry and the exit of the storage element by element did not come out in two minutes. Fixing the shape at entry, written as `requires { ∀ j. … → a[j] ≡ 0 }`, takes 0.3 seconds.
- Verifying several functions with quantifiers in one run. It slows as the expressions pile up, so split them with `--only` or raise `--timeout`.
- The obligation itself comes out, but whether a path is reachable does not. That too is left unchecked rather than reported as proved.

A quantifier in the invariant of a *type* is where this bites hardest. A type for a sorted sequence was tried in the dependent-type library: its invariant is `∀ i. ∀ j. i ≤ j → data_[i] ≤ data_[j]`, which is unfolded at every member call. Even `return a.at(i) <= a.at(j);`, with no loop, did not finish in three minutes, and a binary search did not finish in seven. A range or non-emptiness fits in a type; a relation between values does not fit in a practical time today, so that type is not included.

Most examples take under a second each; only `24-quantifier/forall.cpp`, with its quantifiers, takes about eleven. That the added checks did not slow anything down was measured against an older revision in a separate worktree, counting the verification conditions raised as well: without that count, a speed-up and a lost check look the same.

#### The specification saying what was meant

That the contract holds can be proved; that the contract expresses what was intended cannot. A proof can go through over a specification that is wrong. Formal verification removes the class of errors where the implementation disagrees with the specification; it leaves the class where the specification disagrees with the intent.

### Where trust is placed

The following are assumptions, not things that are proved.

| Assumption | What it covers |
|------------|----------------|
| ClangIR | That it reflects the semantics of C++ faithfully; this verifier reads CIR and judges from it |
| Z3 | That its satisfiability answers are correct |
| The description of the target | That type widths, endianness and the data model are right; they are derived from the CIR module attributes and the target triple |
| The verifier itself | That there is no error in it. Unlike Rattle or CompCert, the verifier is not itself an object of proof |
| Contracts on functions without a body | They are assumed rather than verified, and the report names them as where trust is placed |
| Pointers held in a member | Taken to point at valid storage. A pointer parameter is also examined for null, but there is as yet no way to state a type invariant over a member |
| That a function without a contract initialised what it was given | An object handed to such a call is taken to have been initialised by it. This is the choice that keeps the out-parameter idiom (`fill(&p)`) from being held at fault, and it misses the case where nothing was in fact initialised. An object that was not handed over stays uninitialised, and that is caught |

What is dropped after a call with no contract is not only the contents of storage. The element count, the state of an object, which keys an associative container holds, which member of a union is active, where a pointer to member function points -- everything the callee may have touched is dropped. For a union the dropping is reported as a gap, since letting it through quietly would miss the callee having written another member.

### What needs a different model

Not impossible in principle, but outside this design, which symbolically executes one path of one function at a time.

- The correctness of memory ordering (`memory_order_acquire` / `release`). That needs a model of reordering and visibility
- Thread interleaving as such, which needs the interleavings enumerated. Lock checking works precisely because a cycle in the acquisition order, a forgotten release and an unguarded access are all settled statically, without enumerating interleavings
- Priority inversion, which needs a model of the scheduler and of priorities
- A template itself, as opposed to an instantiation of it. ClangIR holds only instantiations, so only instantiations can be proved; parameter types written `auto` let one contract attach to all of them (see [A contract on a template](#a-contract-on-a-template))

### What came of counting the commonly used types

Contract entries were counted per type and the types with none were worked
through. Saying "this type has no undefined behaviour" up front was wrong twice,
so each was tried before anything was written about it.

| Type | What came of it |
|---|---|
| `bitset` | An index out of range is undefined; the size is written in the type and can be read |
| `valarray` | An index out of range is undefined; the size comes from the constructor |
| `function` | Calling an empty one throws; it is not undefined |
| `flat_map` | Keys read the same as a `map`: adding the spelling was enough |
| `regex` | Taking a result out of a `match_results` that has not matched is undefined |
| `filesystem` | Dereferencing a `directory_iterator` at the end is undefined |
| `chrono` | Holds a length of time and a point in time; a receiving contract is enough |
| `tuple` | The index of `std::get<N>` is checked at translation time, so there is no precondition to break. The value goes through the internal `__tuple_leaf`, so elements are not followed |
| `complex` | No precondition to break: dividing by zero is not undefined but gives inf or NaN. The arithmetic happens inside the library, which the verifier does not enter, so `--check-nan` cannot follow NaN through it |
| `inplace_vector` | libc++ does not have it yet; a unit test fails once it does, so it will not go unnoticed |
| `mdspan` | The verifier has no way to express a multi-dimensional range; an empty contract would be counted as covered, so none is written |

### Only effects are read off a body

When a function without a contract is called, what is read off its body is the
effect -- which storage was written, what was done with resources -- and not the
value written. Default member initialisers are where this shows.

```cpp
struct Plain { int a = 1; int b = 2; };
int sum() { Plain p; return p.a + p.b; }   // overflow cannot be ruled out
```

Construction is a separate function, so `a` becoming 1 does not reach the
caller. That errs on the safe side, so it is no lie, but a struct with default
values says nothing on its own. A contract on the construction makes it usable
from there on.

### Rewriting the artifact to make it pass

What `--emit-proof` writes is there to be audited. Nine ways of rewriting the
manifest alone to make it look as though the proof passed were tried and closed. Every
obligation is traceable either to a place in the source (`file_name`) or to a
function (`owner`); those that come from a contract -- `ensures`, the frame
condition, a type invariant -- are tied to no source line and are traced by the
function. Every file an obligation came from, headers included, is hashed and
compared on a recheck: with the source alone, editing a header went unnoticed,
which is exactly the case when the substance of the proof lives in a header.

| Rewrite | How it is caught |
|---|---|
| The answer (`refuted` to `proved`) | It no longer squares with the answer the recheck expects |
| The expected answer | The same |
| Removing an obligation | A file is left over that the manifest does not name |
| Emptying the list of axioms | With the same tool version, it is compared against the axioms in place now |
| Emptying the premises taken without verification | They are recounted from the contract files, which are protected by a hash |
| The source name, the standard, what was relaxed | Each obligation's header says the same things, so they disagree |

An artifact with no obligations at all (everything silenced by the relaxing
flags) yields nothing on a recheck, so that is reported as a note.

What was closed, though, is rewriting the manifest alone. Rewrite an obligation's
contents and its hash in the manifest together -- keeping the header and
replacing the formula with something trivially `unsat` -- and the recheck passes.

What `--recheck` establishes is only that **re-solving the obligations the
artifact contains gives the same answers**. It does not establish that those
obligations were derived from the source. Establishing that means running the
verifier again, which is what you do if you do not trust the artifact.

The hashes of the source and the contracts are in the artifact and are compared
against the files on disk when rechecking, so a forger must leave the real source
and contracts in place. The claim -- that this source satisfies this contract --
cannot be redirected, but the evidence behind it can be hollowed out. Without an
external anchor such as a signature, that cannot be closed.

The proof itself cannot be rewritten: each obligation's SMT-LIB2 carries a hash.
What was closed is the record lying.

### What a caller cannot show

A condition the caller has no way to show cannot be a precondition: writing it
makes correct calls fail too.

- The size of what a pointer points at. Requiring of a function taking a `const char*` that "the terminator is inside this region" makes a function that merely calls `strlen(p)` fail, the caller not knowing the size of that region
- The same holds for "the count fits" in operations bounded by a count (`fill_n`, `copy_n`)

Both are carried as clauses only the table can hold (`nul_terminated`, `counted_range`): checked where the size is known, and reported as unchecked where it is not. Writing `size p` in the contract makes a pointer argument checkable too. Letting them through in silence would report that no undefined behaviour occurs, so they are at least reported.

### What is merely unimplemented

- `contract_assert` (Clang does not implement P2900 yet, so it never reaches ClangIR; the same thing is written with `proof_assert` in the body)
- Termination of mutual recursion. A function that calls itself is proved by comparing the measure at the way in with the measure at the call; where two functions call each other there is nowhere to compare. It is not called terminating, and the `decreases` that was written is reported as not in effect

Clang's state here was measured: `clang version 24.0.0git` (`d25851a05ef3`) rejects `-fcontracts` as an unknown argument -- a unit test fails once it is accepted, and `clang/www/cxx_status.html` still marks P2900R14 as `No`. Unlike `pre` and `post`, which an attribute can carry, `contract_assert` is a statement, so there is no annotation to put it on and nothing appears in ClangIR. There is no work to do on the verifier's side; the same thing is written with `proof_assert`.

On encountering this the tool prints `[unsupported]` or `[not verified]` and does not report the function as proved.

The dials between cost and precision are a separate matter. How far a loop is unrolled (`unroll`) and how many pointer parameters are examined for aliasing (`--alias-limit`) both stop by default and report a gap, and both go further when raised. That is a choice about what to pay, not something out of reach.

## FAQ

### Is discharging this with an SMT solver theorem proving?

As logic, yes. The negation of the desired property is shown unsatisfiable, which is a proof of a theorem in a decidable fragment of first-order logic. That it is not enumeration shows in the timing: a function of two `int`s is done in 0.3 s.

In another sense no, and that is where Lean differs.

| | proof_cpp | Lean and the like |
|---|---|---|
| What remains | The answer, and the query it came from, re-solvable as SMT-LIB2 | The proof term itself |
| What re-checking confirms | That the solver's answer is right | That the proof follows the rules of the system |
| Soundness of the system | Z3 is trusted | Traceable down to a small kernel |

So "proved" holds given Z3, ClangIR and this verifier itself. What is taken on trust is listed under [what has to be trusted](#the-difference-in-what-has-to-be-trusted). A proof artifact (`--emit-proof`) carries the query and its assumptions, so another solver can discharge it again (`--recheck`).

### Can second-order logic be handled?

No. Quantification reaches individuals -- indices and values -- and nothing else, so `∀ P. ...` over a predicate or a function cannot be written. A bound variable is always an integer or a bit-vector, and `∀ P. P n → P n` stops with `P` reported as an unsupported function.

This is not a matter of implementation but of what can be discharged. An SMT solver decides fragments of many-sorted first-order logic, and a formula quantifying over predicates falls outside them. Second-order logic under the standard semantics has no complete recursive axiomatisation at all, so no automatic procedure reaches that far.

Plenty of what looks second-order is first-order once written out.

| What one wants to say | How it is written |
|---|---|
| "every element is 7" | `∀ i. 0 ≤ i × i < n → a[i] ≡ 7`, bounded over the index |
| "a property holds inductively" | `lemma ... by induction n`, split into base and step, written per predicate |
| "a function used only in specifications" | `ghost fn`, one fixed uninterpreted symbol, never quantified over |

On induction specifically, the second-order axiom (`∀ P. P 0 × (∀ n. P n → P (n+1)) → ∀ n. P n`) is not among what the verifier has. What it has is a procedure that instantiates that shape for the predicate written, splitting it into base and step for the solver. Expansion per predicate stands in for quantification over predicates.

This is also where a proof assistant parts company. In dependent type theory `Prop` is itself a type, so `∀ P : α → Prop, ...` is expressible; here it is not. What else is out of reach is listed under [what a proof assistant can do and this verifier cannot](#what-a-proof-assistant-can-do-and-this-verifier-cannot).

### How does this differ from sanitizers (UBSan / ASan)?

A sanitizer sees only the path that actually ran. Without an input that takes that path, a violation sitting there never surfaces. This verifier keeps inputs symbolic and covers every input satisfying the preconditions.

The cost is the contract, and the forms that cannot be discharged. A sanitizer always answers when run; this one sometimes answers "unknown".

### How does this differ from static analysis (clang-tidy, cppcheck)?

Static analysis approximates, so warnings land on forms that cannot actually occur. What comes back here is a counterexample or a proof, and a counterexample is a concrete input. Nothing is approximated, so there are no false positives -- "unknown" takes their place.

It also differs from abstract interpretation, which infers ranges. The range of a result is not inferred here: what is written is what gets verified.

### Is the cost of writing contracts worth it?

It depends. Total correctness of a binary search -- no out-of-bounds access, it always terminates, and the result lies between `-1` and `n` -- is five clauses, seventeen verification conditions and 0.4 s. Saying that the element at the position found really equals `key`, or that nothing matches when none is found, needs quantifiers, which is another matter. Relations between values, on the other hand, such as "this sequence is sorted", bring in quantifiers, and then even a two-line function with no loop can fall outside any practical time ([where the expressive power ends](#where-the-expressive-power-ends) has the measurements).

### Where does one start on an existing codebase?

Contracts sit in a separate `.proof` file, so the source needs no change. With no contract the undefined-behaviour checks still apply, so one translation unit can be run as it is and contracts added where counterexamples appear. `--only` narrows it to a function.

### Do tests become unnecessary?

No. What is proved is the contract as written; whether the contract states the right thing is a separate question, and a contract that says the wrong thing is not caught by a proof.

### Is code that passes free of bugs?

That cannot be claimed. What can is that for inputs satisfying the preconditions, no undefined behaviour occurs and the stated postconditions hold. What is assumed is listed under [what has to be trusted](#the-difference-in-what-has-to-be-trusted): ClangIR, Z3, the description of the target, and the verifier itself, which is not among the things it proves.

### Are there false negatives?

Yes, and the deliberate ones are listed under [what has to be trusted](#the-difference-in-what-has-to-be-trusted). An object passed to a function with no contract, for instance, is taken to have been initialised by it -- the choice that keeps `fill(&p)` from being flagged, at the price of missing the case where it really was not initialised.

### How does this relate to C++26 contracts (P2900)?

P2900 checks at run time; this proves statically. The notation is kept close: `pre`, `post` and binding the result are spelled as in P2900. Clang has not implemented P2900, so the `annotate` attribute stands in for now ([Writing contracts](#writing-contracts)). `contract_assert` is a statement and cannot ride on an attribute, so it is out of reach; `proof_assert` in the body says the same thing.

### Why not move to Rust?

What Rust's borrow checking prevents is mostly lifetime errors and data races. Arithmetic overflow is caught at run time in a debug build and wraps by default in a release build; an out-of-range subscript is always a run-time check. This verifier proves those statically. That Rust and Rattle can prove a generic as a generic comes from constraints in the language, which C++ does not offer ([why the template itself cannot be proved](#why-the-template-itself-cannot-be-proved)). What is on offer here is the C++ already written, taken as it is.

### Can templates be proved?

Only instantiations. What appears in ClangIR is the instantiated function, so a contract names it as `add<int>`. Why the template itself is out of reach is under [why the template itself cannot be proved](#why-the-template-itself-cannot-be-proved).

### How much of the standard library does it know?

The preconditions, postconditions, exceptions and complexity the standard states, as far as the 197 entries of the table copy them: dereferencing `std::optional`, the bounds of `std::vector::operator[]`, iterator validity, overlap in `memcpy`, and more. Only part of the standard is copied, so a function it does not know is treated as a function with no contract -- everything it might have touched is discarded.

### How much slower does the build get?

Per function it depends on how the contract is written. The whole example suite -- 436 checks over 89 categories and 147 translation units -- finishes in a few minutes here. Contracts with quantifiers are the exception, and there the unit is minutes rather than seconds.

### Is it ready for production?

Not yet. Quantifiers put some forms out of reach, the standard-library table copies only part of the standard, and writing contracts still leaves plenty of ranges to be spelled out by hand. What works and what does not is set out under [meaning and limits of the verification](#meaning-and-limits-of-the-verification).

## Future work: proving the template itself (a separate repository)

The sharpest limit of this verifier is that a template cannot be proved as a template. What reaches ClangIR is the instantiation, so `add<int>` is within reach while `template <class T> T add(T, T)` -- for every `T` -- is not. What follows is a design for lifting that limit. The work belongs in a separate repository, not this one.

### The obstacle is not the position in the pipeline but the absence of meaning in a bound

One shape worth considering is a C++ extension language carrying proof syntax, proved on the way down to C++. Moving earlier does not by itself solve anything. Proving `template <class T> T add(T, T)` over `T` needs the meaning of `T`'s `+`, and a C++20 concept constrains syntax alone: `std::strict_weak_order` says no more than that a call returning `bool` is possible, while being a strict weak ordering is a precondition in the standard's prose ([concept.strictweakorder]).

Verifiers for Rust solve the same problem by putting meaning on the trait bound. Verus lets a trait's functions carry `requires` and `ensures`, and a generic function sees the trait's specification and nothing else -- an implementation may strengthen an `ensures` but may not add a `requires`. Creusot has `OrdLogic` declare `refl`, `antisym` and the rest as laws. What is needed is not a move between stages but a declaration that puts a formula on a bound.

```
-- A bound carrying meaning, on top of the C++20 concept
trait StrictWeakOrder<T, C> : std::strict_weak_order<C, T, T> {
    fn lt (c : C, a : T, b : T) -> bool      -- an abstraction of c(a, b)

    law irreflexive { ∀ c a.     ¬ lt(c, a, a) }
    law asymmetric  { ∀ c a b.   lt(c, a, b) → ¬ lt(c, b, a) }
    law transitive  { ∀ c a b d. lt(c,a,b) × lt(c,b,d) → lt(c,a,d) }
}

-- A contract on the template itself, proved once under the bound
template<T, C> where StrictWeakOrder<T, C>
fn pick_smaller (a : T, b : T, c : C) -> T {
    ensures { result ≡ a ∨ result ≡ b }
    ensures { ¬ lt(c, b, result) × ¬ lt(c, a, result) }
}

-- The bridge to a concrete type, where C++ operations finally enter
impl StrictWeakOrder<int, std::less<int>> {
    define lt (c, a, b) = a < b
}
```

Within a proof `lt` is an uninterpreted function and the laws are all that give it properties. `define` is the single point where the abstraction meets a C++ operation.

### Not writing a C++ front end

Reading "earlier in the pipeline" as "a parser for a new language" is expensive. Name lookup, overload resolution, ADL and implicit conversions would all have to agree with Clang, and what has to be trusted grows accordingly. Circle wrote a front end equivalent to C++17 on top of LLVM, which shows the size of that undertaking; cppfront goes the other way, translating Cpp2 to Cpp1 and stating plainly that it replaces no standard C++ compiler.

There is a third way. **The uninstantiated template is absent from ClangIR but present in Clang's own AST.** Checked here with `clang++ -Xclang -ast-dump`:

```
|-FunctionTemplateDecl  add
| |-FunctionDecl  add 'T (T, T)'
| |     `-BinaryOperator '<dependent type>' '+'
| `-FunctionDecl  add 'int (int, int)' implicit_instantiation
|       `-BinaryOperator 'int' '+'
```

Both the pattern (`T (T, T)`, `<dependent type>`) and the instantiation (`int (int, int)`) are there. What is missing is not a stage but expressive power in CIR. The front end, then, means reading Clang's AST through libTooling. Of two-phase lookup, the non-dependent names are already resolved by Clang, and what remains is marked as dependent -- `UnresolvedLookupExpr` and its kin. Those dependent names are exactly where a bound carrying meaning supplies the meaning. No private interpretation of C++ enters, and what has to be trusted grows by the single step of reading the AST rather than CIR.

### Dividing the work between the stages

SPARK sets a precedent: its rules are not guaranteed inside a generic, and a `Global` or `Depends` written on one is copied to the instances, so it must hold for all of them. The work divides, but the instance has the last word.

The front end proves the template body once under the bound and emits a set of obligations.

```
-- pick_smaller.obl (generated)
pattern  pick_smaller<T, C>  sha256:…   -- which pattern was proved
require  StrictWeakOrder<T, C>
require  pure(C::operator())
```

For each instantiation the ClangIR stage checks three things: that the laws really hold for the concrete type once `impl`'s `define` is substituted, that the instance in CIR comes from the recorded pattern and was not taken over by a specialisation, and the undefined behaviour that lies outside the bound.

That this division works is shown by `twice<short>` under [A contract on a template](#a-contract-on-a-template). `short + short` is promoted to `int` and truncated on the way back. The front end, seeing `add` as an uninterpreted function, tells no lie about it; the break appears as a counterexample in the middle stage, where `define lt (c, a, b) = a < b` is checked at `short`. **The front end handles no C++ semantics, and the middle stage handles no genericity.**

### The order to build it in

1. Look a concept's name up in a table of axioms at the instantiation level ([90-ordering](#90-ordering) is the first step)
2. Add `trait`, `law` and `impl` to `.proof`, so that a user can state axioms for their own comparator
3. Stop assuming the laws: have the middle stage prove them for the concrete type, and report proved laws separately from assumed ones
4. Add the front end: read the pattern from Clang's AST, prove it once under the `where` clause, emit the obligations, and have the middle stage consume them

Steps 1 to 3 are worth having on their own, so nothing is wasted if step 4 does not arrive.

### What this design still cannot do

- **Specialisations.** One specialisation falsifies what was proved about the template. The middle stage detects specialisations; it does not prove their absence
- **Anything about representation.** Width, alignment, `sizeof` and floating-point rounding are beyond the front end unless the bound pins them down
- **Instantiation outside the bound.** A C++ concept constrains no meaning, so a compiler accepts an instantiation with a comparator that breaks the laws. A verifier can refuse only the translation units it sees
- **An impure comparator.** Modelling a call as an uninterpreted function assumes it is a function of its arguments alone; a comparator that reads state breaks the shape of the axioms
- **Properties a bound cannot state.** Complexity, storage, or "the same comparator was passed" -- whatever does not take the form of an axiom

### Sources

- [Verus -- Traits](https://verus-lang.github.io/verus/guide/traits.html)
- [Creusot -- `OrdLogic`](https://doc.creusot.rs/doc/creusot_std/logic/ord/trait.OrdLogic.html)
- [SPARK 2014 LRM -- Generic Units](https://docs.adacore.com/spark2014-docs/html/lrm/generic-units.html)
- [cppfront -- Overview](https://hsutter.github.io/cppfront/welcome/overview/)
- [Circle](https://github.com/seanbaxter/circle/blob/master/README.md)

## Structure of the implementation

| File | Role |
|------|------|
| [`cirproof/parse.py`](cirproof/parse.py) | Reads the textual form of ClangIR: builds a tree from nested regions and picks up the contracts in `#cir.annotation` |
| [`cirproof/cirtypes.py`](cirproof/cirtypes.py) | CIR types, keeping signedness and bit width |
| [`cirproof/target.py`](cirproof/target.py) | Knowledge of the target environment and of the C++ standard |
| [`cirproof/spec.py`](cirproof/spec.py) | Parsing of specification files and in-source contracts |
| [`cirproof/axioms.py`](cirproof/axioms.py) | The starting point: what is assumed about the language and the standard library (`--list-axioms`) |
| [`cirproof/symexec.py`](cirproof/symexec.py) | Symbolic execution and generation of verification conditions |
| [`cirproof/dependent.py`](cirproof/dependent.py) | The verifier's knowledge of the library of value-dependent types; writes out the contracts of each instantiation |
| [`tools/dependent-repo/`](tools/dependent-repo/) | Builds that library into a form that can be shipped on its own |
| [`cirproof/certificate.py`](cirproof/certificate.py) | The proof artifact: verification conditions written out as SMT-LIB2 and solved again (`--emit-proof` / `--recheck`) |
| [`cirproof/driver.py`](cirproof/driver.py) | Invoking Clang, discharging conditions with Z3, reporting |

### How verification conditions are built

The body of a function is executed symbolically, path by path, collecting the conditions that must hold. For each condition the solver is asked whether `path condition ∧ ¬condition` is satisfiable; if it is, the model is shown as a counterexample.

When a loop has an invariant, it is not unrolled. Instead the proof splits into three parts.

1. The invariant holds when the loop is first reached
2. From an arbitrary state satisfying the invariant and the loop condition, one iteration re-establishes the invariant
3. The state after the loop follows from the invariant and the negation of the loop condition

For step 2 the storage written by the loop body is replaced by unknown values. If the target of a write cannot be determined, verification is abandoned rather than producing an unsound proof.

### How specification expressions are treated

Expressions in specifications should read as integers that do not overflow, so CIR values are sign-extended into sufficiently wide bit vectors and evaluated with bit-vector arithmetic. Using mathematical integers (Z3's `Int`) makes the formulas unsolvable once bit operations are mixed in, hence the choice to keep everything in one theory.

Solvers cannot handle division on wide bit vectors, so when the divisor is symbolic the operands are first narrowed to the width of the target type. That the narrowing is valid — that the values fit in that width — is itself added as a proof obligation, so soundness is preserved. When the divisor is a constant no narrowing happens, which keeps expressions such as `(a + b) / 2` usable as written.

## License

MIT License. See [LICENSE](LICENSE).
