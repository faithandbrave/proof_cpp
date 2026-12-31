# proof_cpp — ClangIR と LLVM IR の間に置く C++ 関数の定理証明器

[English](README.md) | 日本語

C++ の関数を ClangIR (CIR) の段階で読み取り、未定義動作が起きないことと、別ファイルに書いた契約を満たすことを SMT ソルバ (Z3) で証明する。
証明が通ったときだけ、同じ経路で LLVM IR まで降ろす。
契約の記法は Rattle と、その契約を書く証明支援系 AnTT に寄せてある。

```
C++ ソース ──clang -fclangir──▶ ClangIR ──[ proof_cpp ]──▶ LLVM IR ──▶ 機械語
                                   │             │
                              契約 (.proof)   C++ 言語仕様の知識
                              契約 (pre/post)  ターゲット環境の知識
```

## 必要なもの

- ClangIR を有効にした Clang
- Python 3.10 以降と Z3

ClangIR を使うドライバオプション `-fclangir` は LLVM 21 から入っているが、CIR の生成自体がまだ揃っていくところなので、この検証器は次のリリースである LLVM 24 を対象にしている。
動作確認は `clang version 24.0.0git` で行った。
LLVM のリリースは半年ごとで（23.1.0 は 2026-08-25）、LLVM 24 は 2027 年前半の見込みである。
それまでは main ブランチをビルドして使う。

ClangIR はビルド時に既定で無効 (`CLANG_ENABLE_CIR` が `OFF`) なので、有効にしてビルドする。
MLIR は依存として自動的に引き込まれるため、プロジェクトに並べなくてよい。

```sh
cmake -S llvm -B build -G Ninja \
  -DLLVM_ENABLE_PROJECTS=clang \
  -DCLANG_ENABLE_CIR=ON \
  -DCMAKE_BUILD_TYPE=Release
ninja -C build clang
```

Python 側:

```sh
python3 -m venv .venv
./.venv/bin/pip install z3-solver
```

clang の場所は環境変数 `PROOF_CPP_CLANG` か `--clang` で指定する。

```sh
export PROOF_CPP_CLANG=/path/to/llvm/build/bin/clang++
```

環境変数の代わりに、リポジトリ直下の `.env.local` に書いてもよい（手元用の設定なのでリポジトリには含めない）。
どちらも無ければ `PATH` 上の `clang++` を使う。

```sh
echo 'PROOF_CPP_CLANG=/path/to/llvm/build/bin/clang++' > .env.local
```

ClangIR が無効な clang を指していると、その旨を伝えて止まる。

## 使い方

### インストール

```sh
git clone https://github.com/faithandbrave/proof_cpp.git
cd proof_cpp
python3 -m venv .venv
.venv/bin/pip install -e .          # lint も回すなら .[dev]
```

ClangIR 入りの clang の場所は、`PROOF_CPP_CLANG` 環境変数か `--clang` で渡す。

```sh
export PROOF_CPP_CLANG=/path/to/clang++
```

### 試す

証明は C++ ソースには書かない。証明したい関数を書いたソースと同じ名前の `.proof` を、別ファイルとして同じディレクトリに置く。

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

素朴なほうは `lo + hi` が桁あふれするので反例が出て、`lo + (hi - lo) / 2` は証明できる。
記号は ASCII でも書ける（`≤` は `<=`、`×` は `&&`、`≡` は `==`）。

### ビルドに組み込む

CMake でビルドの一部として走らせる例が [`examples/cmake-project/`](examples/cmake-project/) にある。
[`cmake/ProofCpp.cmake`](examples/cmake-project/cmake/ProofCpp.cmake) を自分のプロジェクトへ持っていき、検証したいターゲットに結びつける。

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

契約を満たさない関数があるとビルドがそこで止まるので、証明していないコードが成果物に入らない。
ソースと同名の `.proof` も依存に入るため、契約を直せば検証し直される。
契約をヘッダに書くなら `HEADERS` にそのヘッダを挙げる。
CMake は検証コマンドが何を include するかを知らないので、ここに挙げないとヘッダを直しても検証し直されない。
呼び出し先の契約がほかの翻訳単位にあるときは `SPECS` にその `.proof` を並べる。
渡さないと、その呼び出しは「外部関数」として素通りし、事前条件が義務にならない。

```cmake
proof_cpp_verify(app ALL
    SOURCES ${CMAKE_CURRENT_SOURCE_DIR}/src/main.cpp
    HEADERS ${CMAKE_CURRENT_SOURCE_DIR}/include/geometry.h
    SPECS   ${CMAKE_CURRENT_SOURCE_DIR}/src/clamp.proof)
```

ソースに契約を書くなら、プロジェクト本体のビルドにも `proof_cpp_contract.h` が要る。
検証器は検証のときに自分でこのヘッダを `-include` するが、普通のコンパイラでビルドするときはインクルードパスが通っていないと構文エラーになる。
`ProofCpp.cmake` が `proof_cpp::contract` というターゲットを定義するので、それを結びつける。

```cmake
target_link_libraries(geometry PUBLIC proof_cpp::contract)
```

### 実行の仕方

```sh
./verify examples/01-integer/midpoint.cpp              # 同名の .proof を自動で読む
./verify examples/01-integer/add.cpp --env             # 前提にしている環境も表示する
./verify examples/01-integer/shift.cpp --std c++20     # 言語バージョンを変える
./verify examples/01-integer/undefined_behavior.cpp --all   # 契約が無い関数も UB 検査する
./verify foo.cpp --emit-llvm foo.ll         # 証明が通ったときだけ LLVM IR を出す
./verify foo.cpp --instantiate 'Ring<int, 4>'  # テンプレートを実体化してから検証する
./verify foo.cpp --emit-proof proof/        # 証明の成果物（SMT-LIB2）を書き出す
./verify --recheck proof/                   # 書き出した証明を別経路で解き直す
./verify foo.cpp -X=-Iinclude               # コンパイラへ引数を渡す（1 つずつ `=` で繋ぐ）
./verify foo.cpp --only f --only g          # 関数を絞る（マングル名でも指せる）
./verify foo.cpp --unroll 16                # 不変条件の代わりにループを展開する回数
```

実プロジェクトに当てるときは、次の 4 つがそろっていると楽になる。

```sh
# インクルードパス・マクロ定義・言語バージョンを compile_commands.json から拾う
./verify src/foo.cpp --compile-db build

# 呼び出し先の契約がほかの翻訳単位にあるときは、その .proof を並べて渡す
./verify src/main.cpp -s src/clamp.proof -s src/buffer.proof

# CI から読むための JSON。どの関数のどの条件が落ちたかが、位置つきで入る
./verify src/foo.cpp --json proof.json --fail-on refuted

# 既存のコードに当てはじめるとき。いまの未証明を控え、新しく増えたぶんだけ失敗にする
./verify src/foo.cpp --all --write-baseline proof.baseline
./verify src/foo.cpp --all --baseline proof.baseline
```

### 証明の成果物を残す

既定では、証明が通ったあとに残るのは報告の文面だけである。
ソルバが「充足不能」と答えたことを信じるほかない。
`--emit-proof` を付けると、ソルバへ渡した問いそのものを書き出す。

```sh
./verify examples/01-integer/add.cpp --emit-proof proof/
```

検証条件 1 件につき `.smt2` が 1 枚でき、それを束ねる `manifest.json` が並ぶ。
`.smt2` は標準の SMT-LIB2 なので、この検証器を通さずに解ける。

```sh
$ z3 proof/add-signed-overflow-0001.smt2
unsat
```

`unsat` が、この 1 件の証明である。
「パス条件 ∧ ¬(成り立つべき条件)」を満たす値が無い、つまりどのパスでも条件が成り立つ、という意味になる。
ファイルの冒頭には、どの関数のどの検査なのか、ソースのどこなのか、どの公理を仮定に置いたのかがコメントとして入る。

`--recheck` は、このディレクトリだけを読んで全件を解き直す。

```sh
$ ./verify --recheck proof/
証明の成果物を読み直す: proof
  書き出したときのソルバ: z3 5.5.0
  いまのソルバ: z3 5.5.0
  ソース examples/01-integer/add.cpp は証明を書いたときと同じ

  検証条件: 2 件（一致 2 / 食い違い 0）
  → 書き出した証明をすべて解き直せた
```

この経路は ClangIR も記号実行も通らない。
マニフェストに書いたハッシュと中身が合わなければ食い違いとして落ちるので、問いを書き換えて通すことはできない。
ソースのハッシュも控えてあるので、コードを直したあとの古い証明が、新しいコードの証明として通ることもない。
反例が出た検証条件も書き出す。そちらは `sat`（反例がある）を期待する側として記録し、解き直して反例が消えていれば食い違いとして報告する。

`--emit-proof` と `--emit-llvm` を一緒に渡すと、書き出した LLVM IR の関数に印が付く。

```llvm
define noundef i32 @_Z3addii(i32 noundef %0, i32 noundef %1) #0 !proof_cpp.verified !2 {
...
!proof_cpp.verified = !{!2}
!2 = !{!"proof_cpp", !"_Z3addii", i64 2, !"a5efdfc2...（マニフェストのハッシュ）"}
```

検証条件をすべて通した関数にだけ付く。
後段の道具から「どの関数が検証済みで、その根拠はどの成果物か」を辿れるようにするためである。

成果物が取り除くのは、**ソルバの答えを信じていること**だけである。
記号実行が C++ の意味を正しく写しているかどうかは、この成果物では確かめられない。
問いが間違っていれば、その間違った問いが `unsat` だと確かめられるだけになる。

絞り込みに使える種別の名前は `./verify --list-kinds` で並ぶ。
`--ignore-kind signed-overflow` のように、まだ見たくない検査を外せる。

実行例:

```
$ ./verify examples/01-integer/midpoint.cpp
── 関数 midpoint_naive  [_Z14midpoint_naiveii] ────────────
  契約の出どころ: 仕様ファイル
  検証条件: 2 件（証明 0 / 反例 2 / 不明 0）
  [反例] 未定義動作: 符号付き整数のオーバーフロー
         符号付き整数の加算によるオーバーフロー（!s32i）
         該当: examples/01-integer/midpoint.cpp:5:13
                   return (lo + hi) / 2;
                           ^
         反例: hi = 2147483647, lo = 1073741828
  [反例] 事後条件
         事後条件 `result ≡ ( lo + hi ) / 2`
         該当: 4 行目
         反例: hi = 2114894588, lo = 1309145798
  → 証明できなかった

── 関数 midpoint_safe  [_Z13midpoint_safeii] ──────────────
  検証条件: 4 件（証明 4 / 反例 0 / 不明 0）
  → 証明できた: 未定義動作が起きず、事後条件を満たす（部分正当性）
```

反例の `該当:` は、ClangIR の `loc` から引いたソースの位置である。
`--show-cir` を付けると、対応する ClangIR の演算も併せて出る。

### 終了コード

| コード | 意味 |
|---|---|
| 0 | 失敗なし |
| 1 | 反例、不明、未検証、未対応、契約の照合漏れのいずれかがある |
| 2 | 使い方の誤り（仕様ファイルの構文誤り、検証対象が無い、`--only` が当たらない） |

どこまでを失敗とするかは `--fail-on` で選ぶ。
`refuted` なら反例だけ、`unknown` なら反例と不明、既定の `any` は未検証も数える。

## なぜ ClangIR と LLVM IR の間なのか

未定義動作の証明に必要な情報は、LLVM IR へ降りる過程でほとんど失われる。

| 情報 | ClangIR | LLVM IR |
|------|---------|---------|
| 整数型の符号 | `!cir.int<s, 32>` / `!cir.int<u, 32>` として残る | `i32` に潰れて区別できない |
| 符号付きオーバーフローが未定義動作であること | `cir.add nsw` | `add nsw`（最適化で落ちうる） |
| 整数昇格 | `cir.cast integral` として明示される | 暗黙に消える |
| 制御構造 | `cir.if` / `cir.for` / `cir.while` のリージョン | 基本ブロックと分岐に平坦化される |
| 局所変数の名前 | `cir.alloca "x"` | `%1` などの番号 |
| 初期化の有無 | `cir.alloca "x" init` の `init` 属性 | 区別できない |
| 短絡評価 | `cir.ternary` の入れ子として保存される | 分岐に平坦化される |

一方で、AST よりは低い位置にあるため、オーバーロード解決やテンプレート実体化はすでに済んでおり、意味論が一意に定まっている。
構造化制御フローがそのまま残っていることも効いていて、基本ブロックの集合に対する不動点計算ではなく、ホーア論理に沿った素直な検証条件の生成ができる。
基本ブロックに分かれるのは `goto` を書いた関数だけで、そこではラベルを証明の切れ目として扱う（[goto で書かれた制御フロー](#goto-で書かれた制御フロー)）。

## 何を証明しているのか

証明できたと報告するのは、事前条件を満たすあらゆる入力について、

- その関数の中で未定義動作が起きないこと
- 関数が戻るならば、事後条件に書いた性質が成り立つこと（部分正当性）

である。
入力の個数は有限ではないので、総当たりではなく、入力を記号のまま扱って論理式を解いている。
`int` 2つなら 2^64 通りの組み合わせがあるが、`midpoint_safe` の証明は 0.1 秒で終わる。

注意が要るのは、出力の範囲は自動で求まるのではなく、書いたものを検証する点である。
`ensures 0 <= result && result <= 100` と書けば、その範囲に収まることを証明する。
何も書かなければ、未定義動作が起きないことしか言わない。
値域を自動で推論する抽象解釈とは、そこが違う。

## ヘッダとソースに分かれているとき

C++ のいちばん普通の構成は、宣言がヘッダにあり、定義が `.cpp` にあり、呼び出し側はまた別の `.cpp` にある、というものである。
契約を 1 か所に書いて、定義側と呼び出し側の両方で使うには、次の 2 つの道がある。
どちらも [`examples/28-translation-unit/`](examples/28-translation-unit/) に動く形で置いてある。

**ヘッダの宣言に書く。** `pre` / `post` をヘッダの宣言に付けると、Clang がそれを定義にも伝えるので、定義のある翻訳単位でも、呼び出すだけの翻訳単位でも同じ契約が使われる。
引数は `arg0` / `arg1` と番号で指す。
宣言には仮引数の記憶域がなく、ClangIR に仮引数名が残らないため、名前で書くと呼び出し側で解決できない。

```cpp
// shape.hpp
namespace shape {
int clamp_to(int value, int hi)
    pre(0 <= arg1)
    post(r: 0 <= r && r <= arg1);
}
```

**契約ファイルに書いて `-s` で渡す。** ヘッダに注釈を入れたくないなら `.proof` に書く。
こちらは仮引数名をそのまま使える。
呼び出し側の翻訳単位には本体が無いので、契約は検証されず仮定として使われ、報告は「信頼の置きどころ」としてその名前を挙げる。

```sh
./verify caller.cpp -s library.proof
```

契約を書いた関数が、その翻訳単位の ClangIR に見つからないときは警告が出る。
ソースと同じ名前の `<source>.proof` に書いた名前が見つからなければ、綴りの誤りとみなして失敗にする（近い名前も出る）。
`-s` で明示したファイルは、ライブラリ全体の契約を渡す使い方があるので警告にとどめる。
そちらも失敗にしたいときは `--strict-spec` を付ける。

### クラスをヘッダで宣言するとき

メンバの名前は ClangIR の `cir.get_member` にしか現れない。
そのメンバに触るコードが同じ翻訳単位にないと、契約から名前で指せない。
ヘッダだけを見る翻訳単位でもクラスの契約を使えるよう、型の節に並びを書ける。

```
type Stack {
    member data_ : int* at 0
    member cap_  : int  at 1
    member len_  : int  at 2

    invariant { 0 ≤ len_ × len_ ≤ cap_ }
}
```

構築子は `Stack::Stack`、破棄子は `Stack::~Stack` と書く。
マングル名では同じ本体が C1/C2（破棄子は D0/D1/D2）と複数の実体として現れるが、契約はそのすべてに当たる。
構築子に事後条件を書いておくと、構築した直後のメンバの値が呼び出し側にも伝わる。
これがないと、メンバ関数に事前条件を書いた型を普通に構築して呼ぶ、という形が成立しない。
メンバ関数から戻った時点では、そのオブジェクトの型の不変条件が成り立っているものとして扱う（公開メンバ関数の出口で証明義務にしているため）。

全体は [`examples/29-class/`](examples/29-class/) にある。

### テンプレートに契約を書くとき

ClangIR に現れるのは実体化されたものだけで、テンプレートそのものは現れない。
そのため、証明できるのも実体化されたものだけになる。
関数テンプレートは `add<int>`、クラステンプレートのメンバ関数は `Box<int>::twice` という綴りで指す。

```
-- その実体だけに当たる
fn twice<int> (v : int) -> int {
    requires { -1073741824 ≤ v × v ≤ 1073741823 }
    ensures  { result ≡ 2 * v }
}
```

実引数を書かなければ、実体化されたものすべてに当たる。
どの実体にも当てるときは、引数の型を `auto` と書く。

```
-- int でも long でも、実体化されたものすべてに当たる
fn twice (v : auto) -> auto {
    requires { -1073741824 ≤ v × v ≤ 1073741823 }
    ensures  { result ≡ 2 * v }
}
```

実引数を書いた契約と書かない契約を両方置くと、同じ関数に 2 つの契約が当たる。
どちらが効いたのか報告から分からないので、これは誤りとして止める。

クラステンプレートも同じで、型の節に `type Ring<int, 4>` と書けばその実体だけに、`type Ring` と書けばすべての実体に当たる。
非型テンプレート引数は値をそのまま書く。
構築子は `Ring<int, 4>::Ring`、破棄子は `Ring<int, 4>::~Ring` と書く。

呼び出すコードが同じ翻訳単位にないテンプレートは、実体化されないので契約が当たらない。
クラスの API を一通り検証したいなら、明示的実体化を書く。

```cpp
template class Ring<int, 4>;   // メンバ関数がすべて ClangIR に現れる
```

ソースを書き換えたくないときは `--instantiate` で指定する。
検証器が、ソースを取り込んで実体化だけを書いた翻訳単位を組み立てる。
報告に出る位置は取り込んだ先のものなので、ソースの行がそのまま指される。

```sh
./verify foo.cpp --instantiate 'Ring<long, 2>'    # クラステンプレート
./verify foo.cpp --instantiate 'twice<short>'     # 関数テンプレート
```

**どの実体で検証するかは、証明の意味に効く。**
`twice` の契約（`ensures result ≡ 2 * v`）は int と long の実体では通るが、`--instantiate 'twice<short>'` を足すと反例が出る。
`short + short` は `int` へ昇格してから計算され、結果を `short` へ戻すところで切り詰められるためである。
実際に使っている実体が通っても、別の型で実体化した瞬間に破れる契約がある、ということが見える。

全体は [`examples/36-template/`](examples/36-template/) にある。

### なぜ「テンプレートそのもの」を証明できないのか

ClangIR に実体化したものしか現れないのは、実装の都合ではなく C++ の仕様の帰結である。
テンプレートの本体の意味は、実引数が決まるまで定まらない。
依存名の名前解決（二段階名前検索）、オーバーロード解決、`if constexpr`、`sizeof`、そして何より**特殊化**（`vector<bool>` のように、ある実引数だけ中身が別物になる）があるためである。
テンプレートについて一度証明したことは、特殊化が 1 つあるだけで偽になる。

ClangIR の生成側でも、依存型に出会った宣言はそこで打ち切られる（`CIRGenTypes.cpp` で `isDependentType()` を見て戻る）。
パラメタライズドタイプを持つ CIR を出すには、CIR の型そのものに型引数を足し、依存した AST に対する生成経路を作ることになる。
そのうえで本体の意味を実引数なしに決めるには、インターフェースを完全に縛る仕組み（Rust のトレイト境界のようなもの）が要る。
C++ のコンセプトは構文的な制約であって、意味を縛るものではない。
つまりこれは、コンパイルオプションで足せる範囲ではなく、別の言語を用意する話になる。
Rattle や Rust が「ジェネリクスのまま証明できる」のは、言語の側でそこを縛っているからである。

### 仮想呼び出しと、基底の契約の引き継ぎ

仮想呼び出しの行き先は、動的な型が決まるまで分からない。
呼び出し側には、**静的な型に書かれた契約だけ**を使って要約する。

```cpp
int double_area(Shape* s)
{
    return s->area() * 2;   // Shape::area の契約だけで、積の範囲が押さえられる
}
```

要約が嘘にならないよう、上書きしている実装には基底の契約を証明義務として課す。

```
基底に書かれた契約を引き継いで検証する: Broken::area ← Shape::area、Square::area ← Shape::area
── 関数 Square::area ──
  → 証明できた
── 関数 Broken::area ──
  契約の出どころ: 基底クラスに書かれた契約（引き継ぎ）
  [反例] 事後条件 `0 ≤ result × result ≤ 10000`
```

この 2 つで、「基底の型を通して呼べば、基底に書いたとおりに振る舞う」という保証になる（振る舞いの部分型、リスコフの置換原則）。
行き先は仮想関数表から引く。
表のどの位置に何が並ぶかは ABI が決めているので、`Derived` の表の同じ位置に別の関数があれば、それが上書きである。

**事前条件は基底のものだけを仮定する。**
派生が自分の事前条件を足して強めることはできない。
基底の型を通して呼ぶ側には、その条件が見えないからである。
派生に `requires` が書いてあれば、使わずに注意として報告する。

基底の実装の**本体**は使わない。
本体から読み取った効果（何も書き換えない、など）も使わない。
それは基底の実装のものであって、派生がそれより多くを書き換えていれば成り立たないためである。
基底に契約が 1 つも書かれていなければ、契約の無い呼び出しとして扱う（呼び出し先が何を書き換えたか分からない、という安全側の扱い）。

多重継承でも同じことができる。
2 つめ以降の基底を通して呼ぶと、`this` をずらしてから本体へ渡す中継が表に並ぶ（`_ZThn8_...`）。
表そのものも基底の部分オブジェクトごとの組に分かれるので、先頭の組を主基底に、続く組を 2 つめ以降の基底に、宣言の順で突き合わせる。
中継は名前から行き先を読んで、上書きしている本体に対応づける。

```
基底に書かれた契約を引き継いで検証する: Record::bytes ← Sized::bytes
```

仮想継承（`virtual` を付けた基底）は拾わない。
拾えなければ、その仮想呼び出しは契約の無い呼び出しとして扱われる。

全体は [`examples/42-virtual/`](examples/42-virtual/) にある。

## 関数をまたいだ検証

関数呼び出しは、呼び出し先の本体を展開するのではなく、契約に置き換えて扱う。

- 呼び出し先の `requires` は、呼び出し側の証明義務になる
- 呼び出し先の `ensures` は、呼び出し側では仮定として使える

こうすると、各関数を独立に検証しながら、連鎖によってプログラム全体で「有効な範囲の値しか流れない」ことが保証される。
[`examples/05-contract/pipeline.cpp`](examples/05-contract/pipeline.cpp) では、`percentage` の事前条件を転送していない `report` だけが落ちる。

```
── 関数 report ──
  [反例] 呼び出し先の事前条件
         `percentage` の事前条件 `whole > 0` を呼び出し前に満たす
         反例: whole = 0
── 関数 safe_report ──
  → 証明できた: 未定義動作が起きず、事後条件を満たす（部分正当性）
```

## 呼び出し先が書き換える範囲

関数が何を書き換えるかを `modifies` に挙げる。
呼び出し側では、挙がっている記憶域の内容だけを未知に戻し、それ以外は呼び出し前の知識をそのまま使う。

```
fn set_to (p : int*) (v : int) -> void {
    requires { p ≢ nullptr }
    modifies { p }
    ensures  { *p ≡ v }
}
```

[`examples/05-contract/frame.cpp`](examples/05-contract/frame.cpp) では、書き換えた側と書き換えていない側のどちらも証明できる。

```cpp
int use_written()       // → result ≡ 42 を証明できる
{
    int x = 0;
    set_to(&x, 42);
    return x;
}

int use_untouched()     // → result ≡ 2 を証明できる
{
    int x = 1;
    int y = 2;
    set_to(&x, 42);
    return y;
}
```

書き換える範囲を限って書くこともできる。
`modifies { p[0 .. n - 1] }` と書けば、その外側は変わらないと分かるので、配列の一部だけを埋める関数でも呼び出し元の知識が残る。

```cpp
int keeps_tail()            // → result ≡ 42 を証明できる
{
    int a[8];
    a[7] = 42;
    fill_prefix(a, 4);      // modifies { p[0 .. n - 1] }
    return a[7];
}
```

`modifies` は、呼び出し側で仮定するだけでなく、本体がそれを守っているかも確かめる。
挙げていない記憶域を書き換えていれば反例が出るので、契約と実装が食い違ったままにならない。

```
── 関数 write_both ──      // *p = 1; *q = 2;  だが modifies { p } しかない
  [反例] フレーム条件
         `q` は `modifies` に挙がっていないので、この関数では変わらない
```

契約のない関数を呼んだ場合は、外から触れる記憶域について知っていたことをすべて捨てる。
グローバル変数と、渡したポインタの指す先がそれにあたる。
要素数や `std::optional` が値を持つかといった状態も当てにできなくなる。
これは安全側の近似であり、呼び出し先が何をしたか分からないという事実をそのまま表している。

逆に、契約があって `modifies` を書いていない関数は「何も書き換えない」という宣言になる。
グローバル変数も契約から名前で参照できる。

```
fn bump_counter () -> void {
    modifies { counter }
    ensures  { counter ≡ 1 }
}
```

```cpp
int after_unknown()   // → 反例。bump に契約が無いので counter は分からない
{
    counter = 0;
    bump();
    return counter;
}

int after_bump()      // → result ≡ 1 を証明できる
{
    counter = 0;
    bump_counter();
    return counter;
}
```

## 外部入力の扱い

ユーザー入力やファイルから読んだ値そのものには、何も仮定できない。
本体を持たない関数（外部宣言）の戻り値は、その型が許すどんな値にもなりうるものとして扱う。
`unsigned char` なら 0 から 255、`int` なら `INT_MIN` から `INT_MAX` である。

そのうえで証明するのは、入力の値そのものではなく、受け取った値を検証してから使っていることのほうである。
[`examples/05-contract/input_validation.cpp`](examples/05-contract/input_validation.cpp) を参照。

```cpp
int apply_checked(int value)        // 丸めてから渡す → 証明できる
{
    int percent = read_int();
    if (percent < 0)   { percent = 0; }
    if (percent > 100) { percent = 100; }
    return scale(percent, value);   // scale の事前条件 0 <= percent <= 100 が満たせる
}
```

検証を忘れると、外部入力の具体値つきで反例が出る。

```
  [反例] 未定義動作: 範囲外アクセス
         `a` の範囲外アクセス（要素数 4）
         反例: read_byte() の戻り値 = 4
```

検証せずに外部の保証を信頼したい場合は、本体の無い関数に契約を書く。
この契約は検証されず仮定として使われるため、どこを信頼しているのかが報告に残る。

```
本体の無い関数の契約は、検証せず仮定として使う（信頼の置きどころ）: read_percent
```

信頼境界が1箇所に集まるので、監査の対象を絞れる。
入力を検証するコードを書く（`apply_checked`）か、外部の保証を仮定として明示する（`apply_trusted`）か、どちらを選んだかがソースと報告の両方に現れる。

## ループが止まることの証明

`decreases` に測度を書くと、停止性も証明の対象になる。
測度には、反復ごとに真に減ることと、0 を下回らないことの2つが義務として課される。
両方が成り立てば、そのループは有限回で終わる。

```
fn sum_to (n : int) -> int {
    requires { 0 ≤ n × n ≤ 1000 }

    invariant { 0 ≤ i × i ≤ n }
    invariant { s ≡ i * (i - 1) / 2 }
    decreases { n - i }

    ensures   { result ≡ n * (n - 1) / 2 }
}
```

関数の中のすべてのループに測度を与えて証明できたときだけ、報告が全正当性に変わる。

```
  → 証明できた: 未定義動作が起きず、必ず停止し、事後条件を満たす（全正当性）
```

止まらないループは、どちらの義務が破れたかで原因が分かれる。
[`examples/02-loop/termination.cpp`](examples/02-loop/termination.cpp) の `forgot_to_advance` は `i` を進め忘れているので測度が減らず、`countdown_by_two` は 2 ずつ引いて 0 を跨ぐので下界が破れる。

```
  [反例] 停止性（測度の減少）
         ループ 0 の測度 `n - i` が反復で減る
  [反例] 停止性（測度の下界）
         ループ 0 の測度 `n` が 0 以上である
```

## 再帰が終わることの証明

`decreases` はループだけでなく、自分自身を呼ぶところにも効く。
呼び出しの前後で測度が減ることと、0 を下回らないことを確かめれば、再帰の深さが有限であると言える。

```
fn digit_sum (n : int) -> int {
    requires { 0 ≤ n }
    decreases { n }
    ensures  { 0 ≤ result × result ≤ n }
}
```

事後条件は、再帰呼び出しの結果についても仮定できる。
`digit_sum` では「桁の和は元の数を超えない」という形にしておくことで、足し算が桁あふれしないことまで同時に示せる。

```
── 関数 digit_sum ──
  → 証明できた: 未定義動作が起きず、必ず停止し、事後条件を満たす（全正当性）
```

引数を減らし忘れた `no_progress` は測度が減らず、2 ずつ減らす `even_only` は0 を跨ぐので、それぞれ別の義務が破れる。

## 型を読み替えたアクセス

オブジェクトを、その動的な型と関係のない型で読み書きすると未定義動作になる（[basic.lval]/11）。
最適化がこの規則を前提にするので、動いているように見えて最適化で壊れる、という形で表に出る。

```cpp
int read_as_int(float f)
{
    return *reinterpret_cast<int*>(&f);
}
```

```
  [反例] 未定義動作: 型を読み替えたアクセス
         `f` は `!cir.float` のオブジェクトだが、`!s32i` として読み出している（[basic.lval]/11）
```

許されるのは、オブジェクトの型そのもの、符号だけ違う同じ型、そして `char` / `unsigned char` / `std::byte` としてのアクセスである。
バイトとして覗くのは規格上許されるので通すが、読めた値までは追わず、その旨を注意として出す。

バイト列に置いたオブジェクトへのアクセスは、許す側に倒してある。
placement new で組み立てたものがここに入るので、報告すると正しいコードを咎めることになる。
この向きに倒しているため、`char buf[4]` に `int` として書き込むような、本当は未定義動作の形は見落とす。

ビット列を写したいなら `memcpy` を使う。
これは読み替えではなくコピーなので、何も起きない。
全体は [`examples/46-aliasing/`](examples/46-aliasing/) にある。

## 構築子が初期化し忘れたメンバ

構築子の呼び出しは、ほかの呼び出しと同じように契約で置き換えられる。
それだけだと「呼び出し先が全部書いた」ことになり、初期化し忘れたメンバが見えなくなる。
構築子は本体が見えているので、どのメンバを書いたかを数え、書いていないメンバは未初期化のまま残す。

```cpp
struct Pair {
    int a_;
    int b_;
    Pair(int a) : a_(a) {}       // b_ を初期化していない
    int sum() const { return a_ + b_; }
};
```

```
  [反例] 未定義動作: 不定値の読み出し
         未初期化の `p.b_` を読み出している
```

読み出しが呼び出し先の中にあっても捕まる。
呼び出し先の本体が見えていれば、どのメンバを読むかは分かるので、呼び出し側で確かめられる。

```
  [反例] 未定義動作: 不定値の読み出し
         未初期化の `p.b_` を `Pair::sum` が読み出している
```

完全なオブジェクトの構築子は、基底部分の構築子を呼ぶだけの形で現れる（Itanium ABI の C1 と C2）。
そこを辿らないと何も分からないので、同じクラスの構築子への呼び出しは追う。
一方、`this` をそれ以外の関数へ渡していたり、オブジェクトを丸ごと写したり埋めたりしていれば、何が初期化されたかは決めきれない。
その場合は「初期化したものとして扱う」側に倒す。
報告しない側へ倒すので、初期化し忘れを見落とすことはあっても、起きていないものを報告することはない。

構築子のあとで代入してから読むのは初期化し忘れではないので、何も起きない。
全体は [`examples/45-ctor/`](examples/45-ctor/) にある。

## デストラクタが宣言どおり手放すこと

`frees(owned)` と書いたデストラクタは、本体だけを見て確かめられる。
デストラクタを単体で検証するとき、`this` は外から来たオブジェクトなので、メンバが指している資源の出どころは分からない。
そこを宣言どおり「このオブジェクトが握っている」ものとして置くと、本体が本当に手放しているかが問える。

```cpp
struct FileGuard {
    std::FILE* f;

    explicit FileGuard(std::FILE* handle) pre(arg1 != nullptr) owns(arg1) : f(handle) {}
    ~FileGuard() frees(owned) { std::fclose(f); }
};
```

```
── 関数 FileGuard::~FileGuard ──
  → 証明できた: 未定義動作が起きず、事後条件を満たす（部分正当性）
```

手放し忘れたデストラクタは解放忘れとして、2 回手放すデストラクタは二重解放として出る。

```
  [反例] 資源の解放忘れ
         確保した記憶域を解放しないまま関数を抜けている: *arg0.f
  [反例] 二重解放
         確保されていない `*arg0.f` を解放している（二重解放のおそれ）
```

どのメンバが資源なのかは宣言に書かれていないので、ポインタのメンバがちょうど 1 つのときだけこの仮定を置く。
2 つ以上あると、握っていないものまで手放せと言うことになる。
また、どの種別として確保されたものか（`new` か `malloc` か `fopen` か）は宣言から分からないので、確保と解放の取り違えはここでは問わない。
それは呼び出し側で、確保したところと突き合わせて確かめる。

## 関数ポインタとメンバ関数ポインタ

呼び出しの行き先が変数に入っていても、その変数に何が入ったかを追えていれば、行き先の契約がそのまま使える。
入れた先が局所変数でも、構造体のメンバでも、条件で選んだあとでも変わらない。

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
  契約を使って置き換えた呼び出し: add_one、add_two
  → 証明できた: 未定義動作が起きず、事後条件を満たす（部分正当性）
```

条件で選ぶところでは経路を分ける。
行き先を記号のまま持つと、どちらの契約も使えなくなるからである。

メンバ関数ポインタは、Itanium ABI では {関数の番地, `this` の調整} の組として現れる。
検証器は関数に偶数の番地を割り当て、組の中身を定数として追う。
AArch64 では調整の低い 1 ビットが仮想かどうかを表す。
そのビットが立っていれば、もう一方には関数の番地ではなく仮想関数表の中の位置が入る。
呼び出しは `this` から vptr を読み、その位置を足して行き先を引く形になるので、オブジェクトの先頭から読んだポインタを vptr として扱い、静的な型の表から行き先を引く。
そこから先は、ふつうの[仮想呼び出し](#仮想呼び出しと基底の契約の引き継ぎ)とまったく同じ扱いになる——基底に**書かれた**契約だけで要約し、本体は使わない。

行き先が追えないとき——引数で受け取った関数ポインタなど——は、契約の無い関数を呼んだのと同じ扱いになる。
届く記憶域について知っていたことを捨て、その旨を注意として出す。
null の関数ポインタを呼べば、未定義動作として捕まる。

```
  [反例] 未定義動作: null ポインタの参照外し
         null の関数ポインタを呼び出している
```

全体は [`examples/44-funcptr/`](examples/44-funcptr/) にある。

## goto で書かれた制御フロー

`goto` のある関数は、本体が複数の基本ブロックに分かれ、跳び先が前にも後ろにもなりうる。
検証器はラベルで本体を段に切り、跳躍を追って回す。

前向きの跳躍（後始末へ跳ぶ、入れ子のループを一度に抜ける）は、そのまま経路として辿る。
後ろ向きの跳躍はループなので、ラベルの名前で指して `invariant` と `decreases` を書く。
番号で指す `for` 文のループ（`invariant 0: { ... }`）とまったく同じ扱いになる。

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
  検証条件: 11 件（証明 11 / 反例 0 / 不明 0）
  → 証明できた: 未定義動作が起きず、事後条件を満たす（部分正当性）
```

不変条件を書いたラベルは証明の切れ目になる。
そこへ戻ってきた経路は不変条件を示して閉じ、代わりに「任意の周回」を表す状態から先を見る。
未知に戻す記憶域は、そのラベルから先に実行されうる段だけで決める。
入口で引数を控える書き込みまで含めてしまうと、引数の指す先が分からなくなるからである。

不変条件を書かなければ展開して調べる。
`unroll` の回数だけ戻っても終わらない経路が残れば、ループと同じ文面で注意が出る。

後始末へ跳ぶ C 由来のイディオムは、契約を 1 行も書かずに確かめられる。
確保に失敗した段に応じて通る解放が変わる形でも、どの経路でも漏れず、二重に解放しないことが出る。
[`examples/43-goto/jump.cpp`](examples/43-goto/jump.cpp) の `two_buffers` がその形で、`double_release` は跳び先を取り違えて解放を 2 回通る。
代入を飛び越す `skips_init` は、不定値の読み出しとして捕まる。

## ポインタの有効性と寿命

ClangIR は `cir.scope` でスコープを、`cir.cleanup.scope` でデストラクタ呼び出しを保持しており、`cir.const #cir.ptr<null>` で null を区別できる。
そこで、記憶域ごとに生死を追い、参照外しのたびに有効性を検査する。

```
$ ./verify examples/04-pointer/lifetime.cpp --all
── 関数 dangling ──
  [反例] 未定義動作: 寿命が尽きるオブジェクトへのポインタを返している
         関数内の `x` を指すポインタを返している（呼び出し元では寿命が尽きている）
── 関数 use_after_scope ──
  [反例] 未定義動作: 寿命が尽きたオブジェクトへのアクセス
         寿命が尽きた `y` への読み出し
── 関数 ok_scope ──
  → 証明できた: 未定義動作が起きず、事後条件を満たす（部分正当性）
```

ポインタ引数は、呼び出し元が null を渡しうるものとして扱う。
有効な記憶域を指す場合と null の場合に分けて検査するので、[`examples/04-pointer/pointer.cpp`](examples/04-pointer/pointer.cpp) の `deref` には反例が出る。

```
  [反例] 未定義動作: null ポインタの参照外し
         反例: p = nullptr
```

これを通すには、事前条件で絞るか、関数の中で弾く。
どちらでも証明できる。

同じ型を指すポインタ引数があるときは、呼び出し元が同じオブジェクトを渡す場合（別名）も調べる。
`f(&x, &x)` と書けてしまう以上、別のものだと決めてかかると偽の証明になる。

```cpp
int write_then_divide(int* p, int* q)   // → 反例: p と q が同じ
{
    *p = 1;
    *q = 0;
    return 100 / *p;
}
```

`requires { p ≢ q }` を足せば、同じ本体でも証明できる。
そのかわり、別名でないことを示す義務は呼び出し側へ移る。

引数が3つ以上あるときは、どれとどれが同じでありうるかの分け方をすべて並べる。
3つなら「すべて別々」から「すべて同じ」まで5通り、4つなら15通りになる。
`rotate_three` は `a` と `b` が同じ経路で `*a ≡ old(*b)` が破れ、その分け方が反例に出る。

```
  [反例] 事後条件
         事後条件 `* a ≡ old ( * b )`
         反例: a と b が同じ
```

分け方の数は個数とともに急に増える（5つで52通り、6つで203通り、7つで877通り）ので、7つからは調べきれていない旨を未検証として報告する。
実測では6つで4秒ほど、7つからは分単位になる。

```
fn deref_safe (p : int*) -> int {
    requires { p ≢ nullptr }
}
```

```cpp
int deref_checked(int* p)   // 契約なしで証明できる
{
    if (p == nullptr) { return 0; }
    return *p;
}
```

## ミューテックスとデッドロック

ロックの取得と解放は、C++ の契約にはない拡張として `acquires` / `releases` を注釈で書く。
`lock` と `unlock` は本体を持たない宣言なので、注釈だけが検証器に伝わる。

```cpp
struct Mutex {
    void lock() acquires(this);
    void unlock() releases(this);
};
```

関数ごとに、保持しているロックの集合を追いながら次の4つを検査する。

| 検査 | 内容 |
|------|------|
| 解放忘れ | 関数を抜けるときにロックが残っている。早期 return の経路も含む |
| 二重取得 | すでに保持しているロックを再び取得している（自己デッドロック） |
| 不正な解放 | 保持していないロックを解放している |
| 取得順序の循環 | 翻訳単位の全関数から取得順序を集め、有向グラフの循環を探す |
| 保護されていないアクセス | `guarded_by` を付けた変数に、そのロックを持たずに触っている |

さらに、共有データを守るロックを変数に宣言できる。
注釈は `cir.global` に残る。

```cpp
unsigned shared_counter guarded_by(m);
```

こう書いた変数は、そのロックを保持しているあいだだけ触ってよい。
保持せずに読み書きしていれば、データ競合として報告する。
経路ごとに見ているので、早期 return のときだけロックの外に出ている、といった形も捉えられる。

```
── 関数 conditional ──
  [反例] データ競合: ロックを持たない共有データへのアクセス
         `shared_counter` は `m` が守っているが、ロックを保持しないまま書き込みしている
         反例: x = -1
```

ロックを保持したまま待つことも報告する。
待っているあいだ他のスレッドはロックを取れないので、待たされる側の時間が呼び出し先の都合で決まる。
眠る・入出力・別のスレッドの終了待ち・条件変数の待機がこれにあたる。
ロックを保持したままのループに停止性の測度が無い場合も、止まる保証がないものとして報告する。

```
  [反例] 待ち合わせ: ロックを保持したまま待つ操作を呼んでいる
         `std::this_thread::sleep_for` は待つ操作だが、m を保持したまま呼んでいる
  [未検証] ロック（m）を保持したままのループに停止性の測度が無い。
           止まる保証がないと、ほかのスレッドが待たされ続ける
```

ただしスタベーションそのもの（どのスレッドもいつかは進む）は、この枠組みでは証明も反証もできない。
活性の性質であり、反例が無限の実行になるためである。
扱うには公平性の仮定を置いたモデル検査が要る。
ここで捉えているのは、それを招く構造のほうである。

[`examples/06-concurrency/mutex.cpp`](examples/06-concurrency/mutex.cpp) の `order_ab` と `order_ba` は、それぞれ単体では正しい。
2つを合わせて初めてデッドロックしうることが分かる。

### クラスの中でのロックの追跡

デッドロックは、関数ひとつを見ても決まらない。
どの関数がどの順にロックを取るか、そしてそれがどのスレッドから呼ばれうるかで決まる。
ここでは、どの関数もどのスレッドから呼ばれうるものとして扱う。
呼び出し側を限定していないので、「複数のスレッドが、あるクラスの関数を思い思いに呼ぶ」という使われ方がそのまま検査の前提になる。

呼び出し先が内部で取るロックは、呼び出し側の保持集合には現れない。
そのままでは、一段はさんだだけの循環を取り逃がす。
そこで関数ごとに「この関数を呼ぶと推移的にどのロックを取るか」を呼び出しグラフ上の不動点として求め、呼び出しの時点で保持していたロックとの間に辺を張る。
保持集合は有限なので、相互再帰があっても繰り返しは止まる。

[`examples/06-concurrency/class_locks.cpp`](examples/06-concurrency/class_locks.cpp) の `backward` は `right` を保持したまま `take_left` を呼ぶ。
保持集合に見えるのは `right` だけだが、呼び先が `left` を取るので実質は `right` → `left` であり、`forward` と合わせて循環になる。

ロックには2通りの呼び名を与えている。
関数の中でオブジェクトを区別するインスタンスの呼び名（`q.left`、`this.guard`）と、関数をまたいで同じロックを指す宣言の呼び名（`Pair::left`）である。
解放忘れと二重取得はインスタンスで見る。
`a.m` と `b.m` を順に取るのは二重取得ではないからである。
取得順序は宣言で見る。
別々のスレッドが別々のオブジェクトに対して同じ関数を呼ぶ場合を捉えたいためで、口座振替で有名な形は `Account::guard` → `Account::guard` の自己ループとして出る。

```
── ロックの取得順序 ──
    Account::guard を取る: Account::transfer、use
    left を取る: backward、forward、take_left、use
    right を取る: backward、forward、touch_right、use
  [反例] デッドロック: ロックの取得順序に循環がある
         Account::guard → Account::guard
         同じ宣言のロックを2つ続けて取っている。別々のオブジェクトなら
         それ自体は正しいが、2つのスレッドが逆の組で呼ぶと待ち合わせる。
  [反例] デッドロック: ロックの取得順序に循環がある
         left → right → left
```

クラスのメンバを守るロックは、仕様ファイルの型の節に宣言する。
Clang の Thread Safety Analysis の `GUARDED_BY` と同じ考えで、そのメンバはそのロックを保持しているあいだだけ触ってよい。
メンバに付けた `guarded_by` 属性を ClangIR がまだ扱えない（`emitLValueForField: AnnotateAttr` が未実装）ため、変数と違って注釈では書けない。

```
type Counter {
    guarded_by m { n }
}
```

この宣言は `this` だけでなく、引数で渡された同じ型のオブジェクトにも効く。
`transfer(Account& to)` が `to.balance` を触るなら、`to.guard` を保持しているかが問われる。
自分のロックでは相手のメンバを守れない。

```
── 関数 Account::peek_other ──
  [反例] データ競合: ロックを持たない共有データへのアクセス
         `to.balance` は `to.guard` が守っているが、ロックを保持しないまま読み出ししている
```

ミューテックスは必ずクラス型なので、メンバのロックへのアクセスは CIR では `cir.get_member` にならず、バイトオフセットの計算として出る。
名前はどの演算にも入っていないが、`cir.ptr_stride` に付いた `loc` がメンバの宣言位置を指しているので、そこから読んでいる。
先頭のメンバだけはオフセットの計算が出ないため名前を読む手がかりがなく、`Counter::@0` のようにオフセットで表示する。
ロックを先頭に置かなければ名前のまま出る。

```
── 関数 early_return ──
  [反例] ロックの解放忘れ
         関数を抜けるときにロックを保持したままになっている: a
         反例: x = -1
── ロックの取得順序 ──
  [反例] デッドロック: ロックの取得順序に循環がある
         a → b → a
         別々のスレッドがこの順序で取得すると、互いの解放を待ち合わせうる。
```

## 例外が関数の外へ出ていかないこと

`throws { 条件 }` で、その関数が例外を投げうる条件を宣言する。
`throws { false }` と書けば「投げない」という宣言になり、その関数の中から例外が出ていく経路があれば反例が出る。

`std::optional::value` は値を持たないときに、`std::vector::at` は範囲外のときに例外を投げる。
どちらも規格が定めた動作であって未定義動作ではないが、投げないと宣言した関数の中で飛べば `std::terminate` が呼ばれる。

```
── 関数 unchecked_value ──      // return o.value();
  [反例] 例外: 投げないと宣言した関数から例外が出ていく
         `std::optional::value` が例外を投げる条件 `¬ engaged this` が成り立たない
         反例: o.engaged = 偽
── 関数 checked_value ──        // if (o.has_value()) { return o.value(); }
  → 証明できた
```

`noexcept` の関数は、ClangIR では本体がまるごと `cir.try` で包まれ、その catch が `cir.eh.terminate` を呼ぶ形になる。
これは例外を捕まえるのではなく、飛んできたら終了するという意味なので、捕まえたことにはしない。
ソースに書かれた `try` のほうは捕まえたものとして扱う。

catch 節の中も検証する。
例外が try のどの時点で飛んだかは分からないので、try の本体が書き換える記憶域を未知に戻してから catch へ入る。
事後条件は、ふつうに抜ける経路と catch を通る経路の両方で問われ、catch の中の未定義動作も捕まる。

```
  [反例] 未定義動作: 0 による除算
         該当: examples/15-exception/noexcept.cpp:84:16
                       return 100 / d;
```

ただし、資源の持ち主は try に入る前のものを使っている。
例外が飛んだ時点でどこまで確保が進んでいたかは分からないので、その途中の状態は表せない。
catch へ入ったことは、未検証として報告に出る。

`throw` で抜ける経路でも、確保したものを手放したかは問われる。
巻き戻しで `free` が呼ばれるわけではないので、確保したまま `throw` に達すれば漏れる。
報告が指すのは `return` ではなく、その経路が抜けた場所である `throw` のほうである。

```
  [反例] 資源の解放忘れ
         確保した記憶域を解放しないまま関数を抜けている: malloc で確保した記憶域
         該当: examples/15-exception/noexcept.cpp:104:9
                       throw std::runtime_error("bad");
```

## 浮動小数点数が NaN にならないこと

浮動小数点の演算は IEEE 754 の規則で解く。
NaN は未定義動作ではなく規格が定めた値だが、意図しない NaN は誤りであることが多いので、契約で要求できるようにしてある。

```
fn divide_guarded (a : double) (b : double) -> double {
    requires { ¬ isnan a }
    requires { ¬ isnan b }
    requires { b ≢ 0.0 }
    requires { ¬ isinf a × ¬ isinf b }

    ensures  { ¬ isnan result }
}
```

`isnan` / `isinf` / `isfinite` の述語と、小数のリテラル (`0.0`) が書ける。
比較と四則演算は、どちらかが浮動小数点なら IEEE 754 の意味で解釈する。
`is_nan` の `x != x` が NaN の判定になることも、そのまま証明できる。

契約を書かずに、すべての浮動小数点演算について NaN と無限大を調べることもできる。

```
$ ./verify examples/14-float/nan.cpp --check-nan --all
  [反例] 浮動小数点: 結果が NaN になる
         反例: a = +∞, b = -∞
  [反例] 浮動小数点: 結果が無限大になる
         反例: a = -8.98847e+307, b = 2
```

丸めは最近接偶数への丸めで固定している。

`long double` も扱う。
ClangIR は表現に使う型を中に持つので（`!cir.long_double<!cir.double>`）、幅はそこから取る。
この環境では `double` と同じ 64 ビットだが、C++ では別の型なので、[型を読み替えたアクセス](#型を読み替えたアクセス)の判定では同じものと見なさない。
x87 の拡張倍精度（80 ビット）なら、指数 15 ビット・仮数 64 ビットの形式として解く。

## 参照とイテレータの有効性

列から取り出した参照やイテレータは、その列が変更されると無効になる。
コンテナの記憶域に世代を持たせ、取り出したときの世代を参照の側に覚えておいて、使うたびに照合する。

```cpp
int dangling_reference(std::vector<int>& v)   // → 反例
{
    int& r = v[0];
    v.push_back(1);
    return r;
}

int taken_again(std::vector<int>& v)          // → 証明できた
{
    v.push_back(1);
    int& r = v[0];
    return r;
}
```

```
  [反例] 未定義動作: 無効になった参照・イテレータの使用
         `v` から取り出した参照だが、そのあと `v` が変更されているため、
         この読み出しは無効になっている
```

参照を返す操作 (`operator[]` / `front` / `back` / `data` / `begin` / `end`) には `derives` を、列を変える操作 (`push_back` / `insert` / `erase` / `clear` / `resize` / `reserve` / `assign`) には `invalidates` を宣言してある。
自分で書いたコンテナにも、同じ節を書けば同じ検査が効く。

イテレータは `__wrap_iter`（libc++）や `__normal_iterator`（libstdc++）でラップされ、値で返る。
場所がないので印を付けられないため、入れ物となる変数のほうに「どの列のどの世代から取り出したか」を覚えておき、参照外しの演算子 (`operator*` / `operator->` / `operator[]`) でそこから引き継ぐ。
代入とコピー構築は、入れ替え先がもとの由来を引き継ぐ。
これがないと、取り直したイテレータの追跡がそこで切れる。

### 契約の無い関数をまたぐとき

契約の書かれていない関数を呼ぶと、呼び出し側は呼び先が何をしたのかを何も言えなくなる。
列を変更してイテレータを無効にする関数も、確保して返す関数も、引数を解放する関数も、呼び出し側からは素通りに見える。
だが本体はそこにあるのだから、何をするかは読み取れる。
検証の前に各関数の本体を読み、実引数に置き換えられる形の効果（`invalidates` / `derives` / `allocates` / `frees`）を取り出して、呼び出し側へ契約として渡している。

[`examples/13-invalidation/across_functions.cpp`](examples/13-invalidation/across_functions.cpp) では、`append` の中の `push_back` が呼び出し側のイテレータを無効にし、`head` が返したポインタは呼び出し側で列を伸ばすと無効になる。
`make` が確保して返し `dispose` が引数を解放する組は、確保と解放が別の関数に分かれていても対応が取れていれば証明できる。
確保の種別も読み取るので、`new[]` で確保したものを `delete` で解放すれば報告する。

推論するのは効果だけで、事前条件と事後条件は推論しない。
本体から推論した条件を証明に使うと、書いていない仕様を勝手に強めることになり、どこまでが宣言でどこからが偶然かが分からなくなるためである。
推論した効果にはフレーム条件の検査もかけない。
書き換える先を推論しているわけではないので、「宣言していないから変わらない」とは言えない。
宣言は人が書いたものだけが宣言である。

本体の中の呼び出しがすべて既知だったときに限り、読み取った効果を完全なものとして扱う。
読み切れた関数は、無効化すると分かったときだけ無効化する。
外部関数を呼んでいるなど読み切れなかった関数は、何をするか分からないものとして扱い、渡した列から取り出したイテレータは無効になったものとみなす。
世代を捨てずに繰り上げるのはここが理由で、捨てると次に引いたときに同じ名前の記号が作り直され、古いイテレータの世代と一致してしまう。
無効になっているはずのものが有効に戻る、いちばん危ない向きの誤りになる。

### 局所変数のアドレスが外へ出る経路

関数を抜けた時点で局所変数の寿命は尽きる（[basic.life]/5）。
返す経路のほかに、グローバル変数やメンバへ入れる経路と、呼び出し先に入れさせる経路がある。
入れる先が関数より長く生きるかどうかは、記憶域の親を根まで辿って決める。
局所変数のメンバへ入れるぶんには寿命が同じなので、これは報告しない。

呼び出し先に入れさせる経路は、本体から読み取る。
`keep(int* p) { saved = p; }` は、渡されたものを関数より長く生きるところへ入れる。
この関数自体は正しいので、報告するのは局所変数のアドレスを渡した呼び出し側のほうになる。
静的記憶域を渡すなら問題がない。

```
── 関数 stashed_through_call ──
  [反例] 未定義動作: 関数より長く生きる場所へ局所変数のアドレスを入れている
         局所変数 `x` のアドレスを `keep` へ渡している。
         呼び出し先はこれを関数より長く生きるところへ入れる
```

`std::optional` が値を持つかどうかのような状態も、同じように呼び出しを越える。
`fill(std::optional<int>& o) { o = 1; }` を呼んだあとの `*o` は、`fill` の本体から値が入ると読み取れるので証明できる。

なお C++ の参照は null を取らないので、参照からできた引数では null の場合を調べない。
ClangIR が `llvm.nonnull` を付けているので、それを読んでいる。

## ポインタで渡された領域の境界

配列と違って、ポインタには大きさの情報がない。
契約に `size p` と書いて宣言すれば、添字がその範囲に収まることを検査できる。
実際のコードで境界を越えるのは、ローカル配列よりも、引数で渡されたバッファと長さの組である。

```
fn checked (a : int*) (n : int) (i : int) -> int {
    requires { a ≢ nullptr }
    requires { size a ≡ n }
    requires { 0 ≤ i × i < n }
}
```

宣言しただけで添字を縛らなければ、範囲外の反例が出る。

```
  [反例] 未定義動作: 範囲外アクセス
         `a` の範囲外アクセス（要素数 契約の `size`）
         反例: a.size = 0, i = 2147483646, n = 0
```

ループで埋める場合も同じで、`k <= n` と書けば末尾のひとつ先に書き込む経路が反例として出る。
`k < n` なら、境界内であることと停止することの両方を証明できる。

## 記憶域の確保と解放

ロックと同じ機構で、記憶域の管理も検査できる。
確保する関数に `allocates`、解放する関数に `frees` を宣言しておく。

```cpp
int* allocate_int() allocates(result);
void free_int(int* p) frees(p);
```

解放した記憶域は寿命が尽きたものとして扱われるので、解放後のアクセスは寿命の検査がそのまま捉える。

| 検査 | 内容 |
|------|------|
| 解放忘れ | 関数を抜けるときに確保したままになっている。戻り値として渡すものは除く |
| 二重解放 | 確保されていない記憶域を解放している |
| 解放後のアクセス | 解放済みの記憶域を読み書きしている |

```
── 関数 early_return ──
  [反例] 記憶域の解放忘れ
         確保した記憶域を解放しないまま関数を抜けている: allocate_int() の戻り値
         反例: x = -1
── 関数 use_after_free ──
  [反例] 未定義動作: 解放済みの記憶域へのアクセス
         解放済みの `allocate_int() の戻り値` への読み出し
```

## C++ 標準ライブラリの扱い

標準ライブラリの関数には注釈を書かない。
本体が検証の対象に入らないかわりに、規格が動作を定めているので、その規定を契約として証明器が持っている（[`cirproof/stdlib.py`](cirproof/stdlib.py)）。
マングル名で照合するため、実装ごとの綴りの違い（libc++ の `std::__1` や ABI タグ）は部分一致で吸収する。

| 対象 | 契約 |
|------|------|
| `std::mutex::lock` / `unlock`（`shared_mutex` などを含む） | 取得と解放。二重取得は自己デッドロック |
| `std::recursive_mutex` | 段を重ねて取得でき、取得した段数だけ解放が要る |
| `std::shared_mutex::lock_shared` / `unlock_shared` | 読み取りロックの取得と解放 |
| `std::mutex::try_lock` / `std::unique_lock::release` | 取得できたかどうかが戻り値で決まる、あるいは所有だけ外すため、未対応として打ち切る |
| `std::lock_guard` / `std::unique_lock` / `std::scoped_lock` | 構築で取得し、破棄で解放する。`defer_lock` は取らず、`adopt_lock` は引き継ぎ、`try_to_lock` は未対応として打ち切る |
| `operator new` / `operator delete` | 確保と解放 |
| `std::unique_ptr` / `std::shared_ptr` | 受け取ったポインタを握り、破棄で解放する。空のときの `operator*` は未定義動作 |
| `std::weak_ptr::lock` | 元が消えていれば空の `shared_ptr` を返す。確かめずに使えば報告する |
| `std::optional` / `std::expected` | 値を持つかどうか。`operator*` は値があることが事前条件 |
| `std::vector` / `array` / `span` / `string` | 要素数。`operator[]` は添字が範囲内、`front` / `back` / `pop_back` は空でないことが事前条件 |
| `std::map` / `unordered_map` の `at` / `operator[]` / `find` | `at` は要素が無ければ `out_of_range` を投げる（未定義動作ではない）。`operator[]` は挿入する。`find` は見つからなければ `end()` を返す |
| `std::deque` / `list` / `forward_list` | 要素数。`front` / `back` / `pop_back` は空でないことが事前条件 |
| `std::atomic` の操作 | `load` / `store` / `fetch_add` など。アトミックな操作どうしはデータ競合を起こさないので（[intro.races]/17）、ロックは要らない |
| `std::thread::detach` | 切り離したスレッドは関数を抜けたあとも動き続ける。関数ローカルを渡していれば報告する |
| `std::condition_variable::wait` | 渡したロックは待つあいだ手放される。別のロックを保持したまま待っていれば報告する |
| `std::future::wait` / `get` | 結果が出るまで待つ |
| `std::thread` | 構築で手に入れ、`join` / `detach` で手放す。どちらもせずに破棄すると `std::terminate` が呼ばれる |
| `fopen` / `fclose` | 開いたファイルを閉じたか。`fopen` は失敗すると null を返す |
| `memcpy` / `memmove` / `memset` | 書き換える範囲。`memcpy` はコピー元とコピー先が重なると未定義動作で、重なってよいのは `memmove` だけ |
| `strcpy` / `strlen` など | NUL 終端までの長さに結果が左右され、終端の位置を表せないため、未対応として打ち切る |
| `malloc` / `calloc` / `free` | 確保と解放。失敗すると null を返す。`new` とは種別を分けてあるので取り違えも検出する |
| `operator new (nothrow)` | 失敗すると null を返す（例外は投げない） |

これにより、RAII を使うと手書きより安全だということが証明の形で出る。
[`examples/08-stdlib/lock_guard.cpp`](examples/08-stdlib/lock_guard.cpp) の次の2つは、同じ構造で結果が分かれる。

```cpp
void guarded_early_return(int x)        // → 証明できた
{
    std::lock_guard<std::mutex> g(a);
    if (x < 0) {
        return;
    }
    counter = counter + 1;
}

void manual_early_return(int x)         // → 反例: x = -1
{
    a.lock();
    if (x < 0) {
        return;
    }
    counter = counter + 1;
    a.unlock();
}
```

`new` と `delete` も同じ機構で扱う。
[`examples/08-stdlib/new_delete.cpp`](examples/08-stdlib/new_delete.cpp) では、解放忘れ・二重解放・解放後のアクセスがそれぞれ反例として出る。

デストラクタの呼び出しは ClangIR に `cir.cleanup.scope` として現れるので、どの経路を通っても破棄が走ることを、記号実行がそのまま追える。

`std::optional` では「値を持つか」を状態として追う。
`has_value` や `operator bool` の戻り値をその状態と結びつけるので、判定してから参照外ししていれば証明でき、判定を省いたり向きを取り違えたりすると反例が出る。

```
── 関数 unchecked ──
  [反例] 呼び出し先の事前条件
         `std::optional::operator*` の事前条件 `engaged this` を呼び出し前に満たす
         反例: o.engaged = 偽
── 関数 checked ──
  → 証明できた: 未定義動作が起きず、事後条件を満たす（部分正当性）
```

なお `value()` には事前条件を課していない。
値を持たないときに例外を投げるのは規格が定めた動作であり、未定義動作ではないためである。

連続した列についても同じように、`size()` の戻り値を要素数として覚え、`operator[]` の添字がその範囲に収まることを事前条件として課す。
`at()` には課さない。
範囲外で例外を投げるのは規格が定めた動作だからである。

```
── 関数 off_by_one ──          // if (i <= v.size()) { return v[i]; }
  [反例] 呼び出し先の事前条件
         `std::vector::operator[]` の事前条件 `arg1 < size this` を呼び出し前に満たす
         反例: v.size = 13211731719356416, i = 13211731719356416
── 関数 checked ──             // if (i < v.size()) { return v[i]; }
  → 証明できた: 未定義動作が起きず、事後条件を満たす（部分正当性）
```

## 契約の書き方

### 別ファイルに書く (.proof)

C++ ソースには手を入れず、別ファイルの `foo.proof` に書く（`foo.cpp` と同じディレクトリに、同じ名前で置く）。
拡張子は `.antt` でもよい（Rattle の証明支援系 AnTT のファイルがこの拡張子を使う）。
記法は Rattle と、その契約を書く証明支援系 [AnTT](https://github.com/anthropics/rattle) に寄せてある。
節は `requires { ... }` のようにカッコで囲み、式は AnTT と同じく関数適用を並置で書く。

```
-- 0 から n-1 までの総和
fn sum_to (n : int) -> int {
    requires { 0 ≤ n × n ≤ 1000 }

    invariant { 0 ≤ i × i ≤ n }
    invariant { s ≡ i * (i - 1) / 2 }

    ensures   { result ≡ n * (n - 1) / 2 }
}
```

#### 契約を書く相手の指し方

`fn` のあとに書く名前で、どの関数の契約かを決める。
名前空間やクラスの中にあるものは `::` でつなぐ。
メンバ関数は、第1引数に `this` を取る形で書き、メンバは `this.n` のように指す。

```
fn geo::clamp_to (v : int) (hi : int) -> int { … }

fn Counter::value (this : Counter*) const -> int {
    ensures { result ≡ this.n }
}
```

同じ名前のものが複数あるとき（オーバーロード）は、次の順に見分ける。

| 手がかり | 書き方 |
|----------|--------|
| const 修飾 | 引数のあとに `const` と書く。書かなければ非 const 版に当たる |
| 引数の個数 | `(v : int) (hi : int)` と `(v : int) (lo : int) (hi : int)` |
| 引数の型 | `(v : double) (digits : int)` と `(v : int) (digits : int)` |

どれでも決まらないときは、マングル名をそのまま書ける（`fn _ZN3geo8clamp_toEii … { … }`）。
例は [`examples/22-names/`](examples/22-names/) にある。

#### 型の不変条件

メンバどうしが食い違う形は、関数ごとの契約では捉えられない。
`len` を切り詰め忘れた `shrink` も、その関数だけを見れば整合しているからである。
`type` の宣言に不変条件を書くと、公開メンバ関数の入口で仮定し、出口で証明義務になる。

```
type Buffer {
    invariant { 0 ≤ len × len ≤ cap }
    invariant { 0 < cap → data ≢ nullptr }
    invariant { size data ≡ cap }
}
```

private メンバは外から壊せないので、公開メンバ関数を一通り検証すれば不変条件は保たれる。
この論証は Rust の `unsafe` が担っているものと同じ構造で、`Buffer` を使う側は `data` の境界検査を省ける。
例は [`examples/26-invariant/`](examples/26-invariant/) にある。

不変条件が課されるのは `this` だけではない。
`wreck(Buffer& other)` が `other` を壊せば、壊れた `Buffer` が外に残るのは `this` を壊したときと同じである。
引数で渡された同じ型のオブジェクトにも、入口で仮定し出口で確かめる。

不変条件に書けるのは、この翻訳単位のどこかが触れているメンバに限る。
メンバの名前は CIR の `get_member` にしか現れず、型の表記からは得られないためである。

#### 節の一覧

| 節 | 意味 |
|----|------|
| `requires { … }` | 事前条件。関数の入口で仮定する |
| `ensures { … }` | 事後条件。戻り値は `result`、または `λ r. …` で参照する |
| `invariant { … }` | ループ不変条件。ループが複数あるときは `invariant 1 { … }` と番号を付ける |
| `decreases { … }` | 停止性の測度。ループの反復と再帰呼び出しで減り、0 を下回らないことを証明する |
| `modifies { … }` | その関数が書き換える記憶域。挙げなかったものは変わらない。`p[0 .. n - 1]` と範囲も書ける |
| `derives { … }` | その関数が返す参照・イテレータの取り出し元 |
| `invalidates { … }` | その関数が変更する列。取り出してあった参照が無効になる |
| `throws { … }` | その関数が例外を投げうる条件。`false` と書けば「投げない」 |
| `assume { … }` | 環境に対する仮定。証明はせずに仮定だけする |
| `acquires { … }` | その関数が取得するロック |
| `releases { … }` | その関数が解放するロック |
| `unroll N` | 不変条件を与える代わりにループを展開する回数 |
| `predicate 名 (引数) { 式 }` | ユーザー定義の述語。使うところで展開する |
| `ghost fn 名 (引数) : 型 { axiom { … } }` | 仕様のなかだけで使う関数。公理が決めるぶんだけ性質が分かる |
| `lemma 名 (引数) { requires { … } ensures { … } }` | 補題。証明義務になり、通れば以後の関数で仮定として使える |
| `lemma 名 (n : int) by induction n { … }` | 添字についての帰納法。基底と段階に分けて証明する |
| `s.member` | 構造体のメンバ。`this.n` のように書く |
| `a[i]` | 配列の要素。添字は記号でもよい |
| `∀ i. …` / `∃ i. …` | 量化。ASCII では `forall i. …` / `exists i. …`。範囲は含意で絞る |
| `separated (…) (…)` | 領域がどの2つを取っても重ならないこと。`memcpy` の重なり禁止がこれにあたる |
| `bytes p n` | `p` から `n` バイトの範囲。要素の大きさで割って添字に直す |
| `old (…)` | 関数に入ってきたときの値。事後条件のなかでだけ使える。`*p ≡ old (*p) + 1` のように、変化そのものを書ける |

記号は AnTT の綴りと ASCII の綴りの両方を受け付ける。
C++ ソースに契約を書くときは ASCII のほうが扱いやすい。

| AnTT | ASCII | 意味 |
|------|-------|------|
| `≡` | `==` | 等しい |
| `≢` | `!=` | 等しくない |
| `≤` | `<=` | 以下（`≥` は `>=`） |
| `×` | `&&` | かつ（`∧` も可） |
| `∨` | `\|\|` | または |
| `¬` | `!` | でない |
| `→` | `->` | ならば |
| `λ x. e` | `\x. e` | 関数 |

AnTT には `≥` と `>` がなく、`b ≤ a` と書くのが流儀である。
この検証器は両方を受け付けるが、例では AnTT に倣って `0 < whole` のように書いている。

関数適用は並置で書く。
`abs x`、`max a b`、`cond (0 < x) (r ≡ x) (r ≡ 0)`。
使えるのは `abs` / `min` / `max` / `cond` と、`let x = e in f`、`if c then a else b`。

式の中の整数は、桁あふれしない整数として解釈する。
`a + b ≤ intMax` と書けば、「a と b の（桁あふれしない）和が int に収まる」という意味になる。
使える定数(`intMax`, `sizeMax`, `charBit` など。
`INT_MAX` の綴りも可) はターゲット環境から導出される。
ループ不変条件では、その時点で見えている局所変数を名前で参照できる（ClangIR が `cir.alloca "i"` の形で名前を保持しているため）。
ポインタについては `p ≢ nullptr` と `*p` が書ける。

### 名前を付ける (predicate / ghost fn / lemma)

検証器が持っている語彙（`size`、`separated`、`bytes`）は決まった数しかない。
それ以上の性質に名前を付けるために、述語を定義できる。
述語は使うところで展開するので、記憶域を引数に取れる。

```
predicate sorted (a : int*) (n : int) {
    ∀ j. 0 ≤ j × j + 1 < n → a[j] ≤ a[j + 1]
}

fn binary_search (a : int*) (n : int) (key : int) -> int {
    requires { sorted a n }
}
```

C++ の側に対応する実装がない量は、仕様のなかだけで使う関数として宣言する。
SMT ソルバにとっては未解釈関数で、公理が決めるぶんだけ性質が分かる。
公理は証明の対象ではなく前提なので、読み込んだ時点で矛盾していないかだけを確かめる。

```
ghost fn sum_to (n : int) : int {
    axiom { sum_to 0 ≡ 0 }
    axiom { ∀ k. 0 ≤ k → sum_to (k + 1) ≡ sum_to k + (k + 1) }
}
```

補題は証明義務になり、通れば以後の関数で仮定として使える。
`by induction n` を付けると、SMT ソルバが自分では使えない帰納法を、基底 (n = 0) と段階 (n → n + 1) の 2 つの問いに割って渡す。

```
lemma closed_form (n : int) by induction n {
    ensures { 2 * sum_to n ≡ n * (n + 1) }
}
```

通らなかった補題は仮定にしない。
偽の命題を仮定に入れると、そこから何でも証明できてしまうからである。

補題と公理は、数学の整数（折り返しのない整数）として読む。
プログラムの値はビットベクタで扱っているが、ビットベクタの非線形算術はソルバがほぼ解けず、`2 * sum_to n ≡ n * (n + 1)` のような数学の命題がすべて「不明」になるためである。
両者が混ざるところ（`result ≡ sum_to n` など）では、プログラムの値を数へ持ち上げて突き合わせる。
符号付き整数の加減乗については、折り返さないことをその場で証明義務にしているので、機械の語での計算が数の計算と一致することを仮定として置ける。

補題の引数は整数型だけである。
補題は引数について全称量化した形で仮定に加わるので、記憶域を引数に取ると「記憶域について量化する」ことになり、この論理では表せない。
記憶域についての性質は述語にして、使う場所で展開する。

全体は [`examples/37-ghost/`](examples/37-ghost/) にある。

### 値に依存する型を使う (proof::ranged / proof::fin)

ここまでの契約は、値についての条件を関数ごとに書くものだった。
同じ条件を何度も書く代わりに、条件を型へ移せる。
[`include/proof/dependent.hpp`](include/proof/dependent.hpp) が、そのための型を提供する。

```cpp
#include "proof/dependent.hpp"

int clamp_to_percent(int v)
{
    if (v < 0) { v = 0; }
    if (v > 100) { v = 100; }
    proof::ranged<int, 0, 100> percent(v);   // ここが唯一の検査の場所
    return percent.get();
}
```

`proof::ranged<int, 0, 100>` は「0 以上 100 以下の int」である。
範囲は型の不変条件として持つので、構築のときに一度確かめれば、そのあとは範囲内であることを契約に書かずに使える。

**証明器はこのライブラリを知っている。**
`.proof` にライブラリの型についての契約を書く必要はない。
翻訳単位に `proof::ranged<int, 0, 100>` が現れたら、その不変条件とメンバ関数の契約を証明器が組み立てる（[`cirproof/dependent.py`](cirproof/dependent.py)）。
標準ライブラリにあらかじめ契約が付いているものとして扱うのと同じ扱いだが、`ranged<int, 0, 100>` と `ranged<int, -5, 5>` では文面が変わるので、表に書き並べるのではなく実体ごとに組み立てる。
何を置いたかは、検証の冒頭と `--list-axioms` に出る。

```
== 処理系が知っている、値に依存する型 ==
  proof::ranged<int, 0, 100>
    中身は 0 以上 100 以下の int である（構築のときに確かめる）
```

用意しているのは 4 つである。

| 型 | 何を型が持つか | 何が要らなくなるか |
|----|----------------|--------------------|
| `proof::ranged<T, Lo, Hi>` | 値が `[Lo, Hi]` に入っていること | 使うたびに範囲を書くこと。桁あふれの事前条件 |
| `proof::fin<N>` | 添字が `N` 未満であること | 添字を受け取る側の境界検査 |
| `proof::vec<T, N>` | 長さが `N` であること | `at` の事前条件（添字の型が範囲を持つため） |
| `proof::sized<T>` | 長さと領域の組であること（依存対） | — 長さは実行時に持つので、添字の条件は事前条件として払う |
| `proof::non_empty<T>` | 1 要素以上あること | `front` と `back` の事前条件。長さの下あふれ |
| `proof::not_null<T>` | null でないこと | 参照を外すところでの null の検査 |
| `proof::nonzero<T>` | 0 でないこと | 除数についての条件 |

`proof::fin<N>` が、値への依存が実際に検査を消すところである。

```cpp
int third_element(proof::vec<int, 4> a)
{
    proof::fin<4> k(2);     // 範囲を確かめるのはここだけ
    return a.at(k);         // 事前条件なし。境界は `at` の中で証明できる
}
```

`vec<int, 4>::at` には事前条件が 1 つもない。
それでも範囲外アクセスが起きないことが証明できるのは、引数の型 `fin<4>` が「4 未満である」ことを持っているからである。
値渡しのクラス引数にも型の不変条件が課されるので、関数の中でそれを前提にできる。

長さを実行時に決めるものは、型に書けない。
その場合は長さと領域を組にする。
これは依存型理論の Σ(n : nat). Vec n に当たるもので、C++ の構造体と不変条件で書いた形である。

```cpp
int first_of(int* p, unsigned long n)
{
    proof::sized<int> s(p, n);
    if (s.size() == 0) { return 0; }
    return s.at(0);          // 事前条件 `0 < n` を、この分岐が満たす
}
```

読み出した要素の値も呼び出し側へ渡る。
`at` の事後条件は `result ≡ this.data_[i.i_]` なので、添字を型に持たせたまま要素の値について書ける。

```cpp
int third_element()
{
    proof::vec<int, 4> a{{10, 20, 30, 40}};
    proof::fin<4> k(2);
    return a.at(k);        // → result ≡ 30 が証明できる
}
```

空でない列は、「空でないリスト」を連続した領域として持つ形である。
先頭と末尾を取る操作に事前条件が要らなくなる。

```cpp
int first_and_last(int* p, unsigned long n)
{
    if (n == 0) { return 0; }
    proof::non_empty<int> xs(p, n);
    return xs.front() + xs.back();   // 事前条件なし。末尾の添字も下あふれしない
}
```

末尾の要素は `n_ - 1` の位置にある。
`n_` は符号なしなので、空だと下あふれして巨大な添字になるが、空でないことを型が持っていればそれも起きない。
同じ形で、null でないポインタ（参照を外すところで確かめない）と 0 でない値（除数として渡すところで確かめない）も用意してある。

本当の連結リスト（再帰的なデータ構造）は、この論理では量化できない。
構造についての帰納法が要るからである。
空でない列としてできるのは、連続した領域についてのここまでである。

全体は [`examples/38-dependent/`](examples/38-dependent/) と [`examples/41-nonempty/`](examples/41-nonempty/) にある。

### 本体の途中に書く (proof_assert / proof_assume)

事前条件と事後条件は関数の入口と出口にしか置けない。
途中でどこまで分かっているかを確かめるには、本体に表明を挟む。

```cpp
#include "proof_cpp_contract.h"

int clamp_and_halve(int x) {
    if (x < 0) { x = 0; }
    proof_assert(0 <= x);       // 証明義務になる
    return x / 2;
}

int from_trusted_source(int x) {
    proof_assume(0 <= x);       // 証明せず仮定する。報告に残る
    return x / 2;
}
```

C++26 の `contract_assert` は文であって属性ではないため、`pre` / `post` と同じ形では表現できない。
代わりに本体を持たない関数として宣言してあり、呼び出しが ClangIR に残るのを検証器が横取りする。
引数はその時点までに記号実行された値なので、仕様の構文解析を通さずに使える。

### C++ ソースに書く (pre / post)

C++26 の契約プログラミング (P2900R14) は Clang が未実装である(`clang/www/cxx_status.html` で "No")。
そこで [`include/proof_cpp_contract.h`](include/proof_cpp_contract.h) が、同じ書き味の `pre` / `post` を `annotate` 属性へ展開する。
契約は ClangIR に `#cir.annotation<"pre:...">` として残り、検証器がそれを読む。

```cpp
int average(int a, int b)
    pre(0 <= a) pre(0 <= b)
    post(r: r == (a + b) / 2)
{
    return a / 2 + b / 2 + (a % 2 + b % 2) / 2;
}
```

`post(r: ...)` の結果名束縛も P2900 と同じ形で書ける。
Clang が契約を実装したら、このヘッダの分岐を言語機能側へ切り替え、注釈ではなく契約そのものを ClangIR から読むように差し替えられる。
なお関数内の `contract_assert` は注釈として表現できないため、現状は扱えない。

仕様ファイルとソース内契約は併用でき、両方の節が合わさる。

## 証明器が持っている知識

ここに並ぶものは、**証明するものではなく、証明の出発点として置く公理**である。
符号付き整数の桁あふれが未定義動作であること、`short` 同士の加算が `int` へ昇格してから行われること、`std::vector::operator[]` の添字が要素数未満でなければならないこと。
どれも規格に書いてあることなので、検証器はこれを前提として持っている。

公理がコードのあちこちに埋まっていると、何を前提に証明したのかが読めない。
一覧として [`cirproof/axioms.py`](cirproof/axioms.py) に持っていて、`--list-axioms` で出せる。
各項には、規格のどこに書いてあるかと、検証器のどの検査（証明義務の種別）が守らせているかが付いている。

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

未定義動作の検査を足したのに公理を書き忘れると、単体テストが落ちるようにしてある（`AxiomTableTest`）。
検査と公理の対応が切れると、報告に出てくる「未定義動作」が規格のどの規定なのかを辿れなくなるためである。

### ターゲット環境

ClangIR のモジュール属性から読み取る。
Clang がそのコンパイル対象の ABI を `cir.int_type_width` / `cir.size_type_width` / `cir.triple` / `dlti.dl_spec` として保持しているため、検証器はこれをそのまま公理として採用できる。
`--env` で確認できる。

```
target triple      : arm64-apple-macosx26.0.0
int の幅           : 32 bit
size_t の幅        : 64 bit
ポインタの幅       : 64 bit
エンディアン       : little
```

### C++ 言語仕様

`--std` に応じて、どの演算がどの条件で未定義動作になるかを切り替える([`cirproof/target.py`](cirproof/target.py) の `LanguageModel`)。

| 対象 | 規則 |
|------|------|
| 符号付き整数のオーバーフロー | 未定義動作（`cir.add nsw` などの `nsw` フラグで判定する） |
| 符号なし整数の桁あふれ | 法 2^N で定義された動作 |
| 0 による除算・剰余算 | 未定義動作 |
| `INT_MIN / -1` | 未定義動作 |
| シフト量が型の幅以上、または負 | 未定義動作 |
| 負値の左シフト | C++17 までは未定義動作。C++20 以降は定義された動作 (P0907R4) |
| 符号付き左シフトの桁あふれ | C++17 までは未定義動作。C++20 以降は法 2^N |
| 不定値の読み出し | C++23 までは未定義動作。C++26 ではエラー性動作 (P2795R5) |
| 配列の範囲外アクセス | 未定義動作 |
| null ポインタの参照外し | 未定義動作 |
| 寿命が尽きたオブジェクトへのアクセス | 未定義動作（`cir.scope` でスコープを追う） |
| 寿命が尽きるオブジェクトへのポインタを返す | 呼び出し元での未定義動作として報告する |
| 整数昇格 | `cir.cast integral` として明示されるので、昇格後の型で計算されることを見て取る |
| 浮動小数点から整数への変換 | 切り捨てた値が表せなければ未定義動作。NaN と無限大も同様 |
| 整数から浮動小数点への変換 | 未定義動作にならない（最近接への丸め） |
| 配列の末尾を越えたポインタの作成 | 未定義動作（末尾のひとつ先までは作ってよい） |
| 値を返さずに関数の終わりに達する | 未定義動作（`cir.trap implicit` として現れる） |
| 解放済みの記憶域へのアクセス | 未定義動作 |
| 二重解放、`new[]` と `delete` の取り違え | 未定義動作 |
| `const` オブジェクトと文字列リテラルへの書き込み | 未定義動作（`const_cast` で修飾を外しても同じ） |
| `memcpy` / `memmove` の長さが領域に収まらない | 未定義動作（要素の幅からバイトで数える） |
| `new T[n]` で確保した領域の範囲外アクセス | 未定義動作（確保した大きさから要素数を数える） |
| 終端のイテレータ (`v.end()`) の参照外し | 未定義動作 |
| 非 static メンバ関数を null・解放済み・寿命の尽きたオブジェクトに対して呼ぶ | 未定義動作（ClangIR が `llvm.nonnull` を付ける引数で見る） |
| ロックを持たない共有データへのアクセス | データ競合 |

言語バージョンによる差は実際に結果へ出る。
[`examples/01-integer/shift.cpp`](examples/01-integer/shift.cpp) は C++17 では負値の左シフトと桁あふれの2件で反例が出るが、C++20 では証明できる。

## 例の一覧

例はカテゴリごとにディレクトリへ分けてある。
コメントは日本語と英語を併記している。

ビルドに組み込む例は [`examples/cmake-project/`](examples/cmake-project/) にある。

### 01-integer — 整数演算

| 例 | 内容 | 結果 |
|----|------|------|
| [`add.cpp`](examples/01-integer/add.cpp) / [`add.proof`](examples/01-integer/add.proof) | 整数加算 | 事前条件つきで証明できる。無ければオーバーフローの反例 |
| [`abs.cpp`](examples/01-integer/abs.cpp) / [`abs.proof`](examples/01-integer/abs.proof) | 絶対値 | `intMin < x` が要ることを示す |
| [`max2.cpp`](examples/01-integer/max2.cpp) / [`max2.proof`](examples/01-integer/max2.proof) | 2値の最大 | 条件演算子を含む事後条件を証明 |
| [`divide.cpp`](examples/01-integer/divide.cpp) / [`divide.proof`](examples/01-integer/divide.proof) | 整数除算 | 0 除算と `intMin / -1` の両方が要ることを示す |
| [`add_short.cpp`](examples/01-integer/add_short.cpp) / [`add_short.proof`](examples/01-integer/add_short.proof) | `short` 同士の加算 | 整数昇格により事前条件なしで証明できる |
| [`midpoint.cpp`](examples/01-integer/midpoint.cpp) / [`midpoint.proof`](examples/01-integer/midpoint.proof) | 二分探索の中点 | 素朴な実装は反例、`lo + (hi - lo) / 2` は証明できる |
| [`shift.cpp`](examples/01-integer/shift.cpp) / [`shift.proof`](examples/01-integer/shift.proof) | 左シフト | 言語バージョンで結果が変わる |
| [`undefined_behavior.cpp`](examples/01-integer/undefined_behavior.cpp) | 契約なし | 未定義動作だけを検査して反例を出す |

### 02-loop — ループ

| 例 | 内容 | 結果 |
|----|------|------|
| [`sum_to.cpp`](examples/02-loop/sum_to.cpp) / [`sum_to.proof`](examples/02-loop/sum_to.proof) | 総和 | ループ不変条件から事後条件を証明し、停止性も示す |
| [`termination.cpp`](examples/02-loop/termination.cpp) / [`termination.proof`](examples/02-loop/termination.proof) | 停止性 | 測度が減らない場合と、下界を割る場合を検出 |
| [`container_size.cpp`](examples/02-loop/container_size.cpp) / [`container_size.proof`](examples/02-loop/container_size.proof) | ループの中で変わる要素数 | 入る前の要素数を持ち越さない。不変条件に書けば反復をまたいで追える |

### 03-array — 配列

| 例 | 内容 | 結果 |
|----|------|------|
| [`at.cpp`](examples/03-array/at.cpp) / [`at.proof`](examples/03-array/at.proof) | 添字アクセスと集成体初期化 | 範囲外アクセス・不定値の読み出しを検査し、初期化した要素の値も追う。多次元配列は次元ごとに添字を確かめ、内側の寸法を越えた添字は反例 |

### 04-pointer — ポインタと寿命

| 例 | 内容 | 結果 |
|----|------|------|
| [`lifetime.cpp`](examples/04-pointer/lifetime.cpp) | 寿命 | ダングリングポインタ・null・未初期化ポインタを検出 |
| [`pointer.cpp`](examples/04-pointer/pointer.cpp) / [`pointer.proof`](examples/04-pointer/pointer.proof) | ポインタ引数 | null を渡されうることを前提に検査する |
| [`alias.cpp`](examples/04-pointer/alias.cpp) / [`alias.proof`](examples/04-pointer/alias.proof) | 別名 | 2つ、および3つのポインタ引数が同じオブジェクトを指す場合を調べる。分け方ごとに経路を分ける |

### 05-contract — 契約と関数をまたぐ検証

| 例 | 内容 | 結果 |
|----|------|------|
| [`contract_in_source.cpp`](examples/05-contract/contract_in_source.cpp) | ソース内契約 | `pre` / `post` を ClangIR 経由で読む |
| [`pipeline.cpp`](examples/05-contract/pipeline.cpp) / [`pipeline.proof`](examples/05-contract/pipeline.proof) | 関数をまたぐ検証 | 事前条件を転送しない呼び出し側が落ちる |
| [`frame.cpp`](examples/05-contract/frame.cpp) / [`frame.proof`](examples/05-contract/frame.proof) | フレーム条件 | 書き換えない記憶域の知識が保たれることを示す |
| [`frame_range.cpp`](examples/05-contract/frame_range.cpp) / [`frame_range.proof`](examples/05-contract/frame_range.proof) | 範囲を限ったフレーム条件 | 配列の一部だけを埋める関数のあとでも、範囲外の値が分かる |
| [`side_effect.cpp`](examples/05-contract/side_effect.cpp) / [`side_effect.proof`](examples/05-contract/side_effect.proof) | 呼び出し先の副作用 | 契約の無い関数の後はグローバル変数の値を当てにしない |
| [`input_validation.cpp`](examples/05-contract/input_validation.cpp) / [`input_validation.proof`](examples/05-contract/input_validation.proof) | 外部入力 | 検証漏れを反例で指摘し、信頼境界を明示する |

### 06-concurrency — 並行性

| 例 | 内容 | 結果 |
|----|------|------|
| [`mutex.cpp`](examples/06-concurrency/mutex.cpp) | ロック | 解放忘れ・二重取得・不正な解放・取得順序の循環 |
| [`data_race.cpp`](examples/06-concurrency/data_race.cpp) | 共有データ | `guarded_by` の変数に、ロックを持たずに触っていないか |
| [`class_locks.cpp`](examples/06-concurrency/class_locks.cpp) | クラスの中のロック | ロックが守るメンバ、一段はさんだ取得順序、同じクラスの2つのオブジェクト |
| [`thread_lifetime.cpp`](examples/06-concurrency/thread_lifetime.cpp) | スレッドの寿命 | 切り離したスレッドへローカルを渡していれば反例。join する形と静的記憶域は証明できる |
| [`unique_lock.cpp`](examples/06-concurrency/unique_lock.cpp) | タグ付き構築 | `defer_lock` で構築しただけの状態を、取得済みと取り違えない |
| [`recursive.cpp`](examples/06-concurrency/recursive.cpp) | 再帰ミューテックス | 段数の釣り合いを見る。ふつうのミューテックスの二重取得とは区別する |

### 07-resource — 資源管理

| 例 | 内容 | 結果 |
|----|------|------|
| [`heap.cpp`](examples/07-resource/heap.cpp) | 記憶域 | 解放忘れ・二重解放・解放後のアクセスを検出 |
| [`thread_and_file.cpp`](examples/07-resource/thread_and_file.cpp) | スレッドとファイル | `join` 忘れと `fclose` 忘れを、記憶域と同じ機構で検出 |

### 08-stdlib — C++ 標準ライブラリ

| 例 | 内容 | 結果 |
|----|------|------|
| [`lock_guard.cpp`](examples/08-stdlib/lock_guard.cpp) | `std::mutex` と RAII | 手書きの `lock` / `unlock` は経路で漏れ、`lock_guard` は漏れない |
| [`new_delete.cpp`](examples/08-stdlib/new_delete.cpp) | `new` と `delete` | 解放忘れ・二重解放・解放後のアクセスを検出 |

### 09-optional — `std::optional`

| 例 | 内容 | 結果 |
|----|------|------|
| [`optional.cpp`](examples/09-optional/optional.cpp) | 値の有無 | 判定を省いた場合と、向きを取り違えた場合を検出 |
| [`construct.cpp`](examples/09-optional/construct.cpp) / [`construct.proof`](examples/09-optional/construct.proof) | 状態を変える操作 | 値からの構築・代入・`reset` のあとの状態を追う |

### 10-container — 連続した列

| 例 | 内容 | 結果 |
|----|------|------|
| [`vector.cpp`](examples/10-container/vector.cpp) | 添字アクセスと空の列 | 判定なし・空の列・境界の取り違えを検出し、`empty()` で確かめた形は証明する |

### 11-recursion — 再帰

| 例 | 内容 | 結果 |
|----|------|------|
| [`factorial.cpp`](examples/11-recursion/factorial.cpp) / [`factorial.proof`](examples/11-recursion/factorial.proof) | 再帰の停止性 | 測度が減らない場合と、下界を割る場合を検出 |

### 20-starvation — 待ち合わせ

| 例 | 内容 | 結果 |
|----|------|------|
| [`holding.cpp`](examples/20-starvation/holding.cpp) / [`holding.proof`](examples/20-starvation/holding.proof) | ロック保持中の待機 | 眠る・入出力・有界でないループを検出し、ロックの外へ出した形は証明する |

### 26-invariant — 型の不変条件

| 例 | 内容 | 結果 |
|----|------|------|
| [`buffer.cpp`](examples/26-invariant/buffer.cpp) / [`buffer.proof`](examples/26-invariant/buffer.proof) | 型の不変条件 | 不変条件から `data` の大きさが分かるので、`at` の範囲外アクセスが起きないことを証明する。`len` を切り詰め忘れた `shrink` は出口で反例 |

### 25-move — move したあとの使用

| 例 | 内容 | 結果 |
|----|------|------|
| [`after_move.cpp`](examples/25-move/after_move.cpp) | 移動元の使用 | 自作型は「値が未規定」として未検証に、`unique_ptr` の参照外しは未定義動作として反例に分ける |

### 24-quantifier — 配列の全要素についての性質

| 例 | 内容 | 結果 |
|----|------|------|
| [`forall.cpp`](examples/24-quantifier/forall.cpp) / [`forall.proof`](examples/24-quantifier/forall.proof) | 量化子 | 埋めた配列の全要素がその値になることを、停止性とあわせて証明する。1つおきにしか埋めない実装は不変条件が保たれない |

### 23-assert — 本体に置く表明と仮定

| 例 | 内容 | 結果 |
|----|------|------|
| [`scaffold.cpp`](examples/23-assert/scaffold.cpp) | 証明の足場 | 途中の表明が成り立たないパスを、その地点で指摘する。`proof_assume` は仮定として使い、報告に残す |

### 21-oldvalue — 入口の値

| 例 | 内容 | 結果 |
|----|------|------|
| [`relative.cpp`](examples/21-oldvalue/relative.cpp) / [`relative.proof`](examples/21-oldvalue/relative.proof) | 相対的な事後条件 | `old` で入口の値を指し、1 増やす・足し込む・入れ替えるを証明する。読んでから書く順を誤った入れ替えは反例 |

### 22-names — 契約を書く相手の指し方

| 例 | 内容 | 結果 |
|----|------|------|
| [`overloads.cpp`](examples/22-names/overloads.cpp) / [`overloads.proof`](examples/22-names/overloads.proof) | 名前空間・クラス・const 修飾・オーバーロード | 引数の個数と型、const 修飾で、同じ名前のものを見分ける |

### 19-switch — switch 文

| 例 | 内容 | 結果 |
|----|------|------|
| [`dispatch.cpp`](examples/19-switch/dispatch.cpp) / [`dispatch.proof`](examples/19-switch/dispatch.proof) | 分岐とフォールスルー | `default` の無い経路を残し、`break` の無い case が次へ続くことを追う |

### 18-cmemory — C の確保関数

| 例 | 内容 | 結果 |
|----|------|------|
| [`memcpy.cpp`](examples/18-cmemory/memcpy.cpp) / [`memcpy.proof`](examples/18-cmemory/memcpy.proof) | 領域の重なり | `memcpy` に重なる範囲を渡すと反例。`memmove` と、離れた範囲は証明できる |
| [`malloc.cpp`](examples/18-cmemory/malloc.cpp) / [`malloc.proof`](examples/18-cmemory/malloc.proof) | null の返却 | 確かめずに使う誤り・経路ごとの解放漏れ・`delete` との取り違えを検出 |

### 17-buffer — ポインタで渡された領域

| 例 | 内容 | 結果 |
|----|------|------|
| [`bounds.cpp`](examples/17-buffer/bounds.cpp) / [`bounds.proof`](examples/17-buffer/bounds.proof) | 境界 | `size` の宣言をもとに、添字の範囲と off-by-one を検出 |

### 16-struct — 構造体

| 例 | 内容 | 結果 |
|----|------|------|
| [`member.cpp`](examples/16-struct/member.cpp) / [`member.proof`](examples/16-struct/member.proof) | メンバごとの追跡 | 一部だけ初期化した構造体と、メンバへのポインタを返す誤りを検出 |

### 15-exception — 例外

| 例 | 内容 | 結果 |
|----|------|------|
| [`noexcept.cpp`](examples/15-exception/noexcept.cpp) / [`noexcept.proof`](examples/15-exception/noexcept.proof) | 例外の伝播 | 投げないと宣言した関数から `value()` / `at()` の例外が出ていく経路を検出。catch 節の中も検証し、そこでの 0 による除算は反例 |

### 14-float — 浮動小数点数

| 例 | 内容 | 結果 |
|----|------|------|
| [`nan.cpp`](examples/14-float/nan.cpp) / [`nan.proof`](examples/14-float/nan.proof) | NaN と無限大 | 0 / 0 や ∞ − ∞ を検出し、入力を絞れば NaN にならないことを証明。`long double` も同じ扱い |
| [`to_int.cpp`](examples/14-float/to_int.cpp) / [`to_int.proof`](examples/14-float/to_int.proof) | 整数への変換 | NaN・無限大・範囲外を検出し、確かめた形は証明する |

### 13-invalidation — 参照の無効化

| 例 | 内容 | 結果 |
|----|------|------|
| [`reference.cpp`](examples/13-invalidation/reference.cpp) / [`reference.proof`](examples/13-invalidation/reference.proof) | 参照の有効性 | 列の変更をまたいで参照を使っている箇所を検出 |
| [`iterator.cpp`](examples/13-invalidation/iterator.cpp) | イテレータの有効性 | ラッパ越しの参照外しと、由来を引き継ぐ代入 |
| [`across_functions.cpp`](examples/13-invalidation/across_functions.cpp) | 呼び出しをまたぐ | 契約の無い本体から読み取った効果（無効化、所有権、確保の種別） |
| [`escaping.cpp`](examples/13-invalidation/escaping.cpp) | 局所変数のアドレス | 返す、グローバルやメンバへ入れる、呼び出し先に入れさせる |

### 12-undefined — 未定義動作のパターン集

| 例 | 内容 | 結果 |
|----|------|------|
| [`patterns.cpp`](examples/12-undefined/patterns.cpp) | 一通りの未定義動作 | 整数演算・記憶域・ポインタと寿命・動的記憶域・制御フローの各パターンを1つのファイルで検出 |

### 27-inference — 本体から読み取る効果

| 例 | 内容 | 結果 |
|----|------|------|
| [`effects.cpp`](examples/27-inference/effects.cpp) / [`effects.proof`](examples/27-inference/effects.proof) | 契約の無い関数の効果 | 読み切れた関数、読み切れていない関数、枝の片方だけで起きる効果の 3 つを分けて示す |

### 28-translation-unit — ヘッダとソースに分かれた構成

| 例 | 内容 | 結果 |
|----|------|------|
| [`shape.hpp`](examples/28-translation-unit/shape.hpp) / [`shape.cpp`](examples/28-translation-unit/shape.cpp) / [`caller.cpp`](examples/28-translation-unit/caller.cpp) | ヘッダの宣言に書いた契約 | 定義側でも呼び出し側でも、同じ 1 つの契約が使われる |
| [`caller_via_spec.cpp`](examples/28-translation-unit/caller_via_spec.cpp) / [`library.proof`](examples/28-translation-unit/library.proof) | 契約ファイルを `-s` で渡す道 | 本体が別の翻訳単位にある関数の契約を、仮定として使う |

### 29-class — クラスをヘッダで宣言する

| 例 | 内容 | 結果 |
|----|------|------|
| [`stack.hpp`](examples/29-class/stack.hpp) / [`stack.cpp`](examples/29-class/stack.cpp) / [`stack.proof`](examples/29-class/stack.proof) | 固定長スタック | メンバの並びの宣言、構築子の契約、型の不変条件。容量を確かめずに積むと反例 |

### 30-units — 単位の取り違え

| 例 | 内容 | 結果 |
|----|------|------|
| [`milliseconds.cpp`](examples/30-units/milliseconds.cpp) / [`milliseconds.proof`](examples/30-units/milliseconds.proof) | 秒とミリ秒 | 1000 倍を忘れた変換は事後条件の反例、秒のまま渡すと呼び出し先の事前条件の反例 |

### 31-ringbuffer — 固定長リングバッファ

| 例 | 内容 | 結果 |
|----|------|------|
| [`ring.cpp`](examples/31-ringbuffer/ring.cpp) / [`ring.proof`](examples/31-ringbuffer/ring.proof) | 巻き戻しのある書き込み | 巻き戻しを忘れると領域の外へ書くことを検出 |

### 32-search — 二分探索

| 例 | 内容 | 結果 |
|----|------|------|
| [`binary_search.cpp`](examples/32-search/binary_search.cpp) / [`binary_search.proof`](examples/32-search/binary_search.proof) | 二分探索 | 範囲外を読まず必ず止まることを証明。区間が狭まらない実装は測度の反例 |

### 33-state — 状態機械

| 例 | 内容 | 結果 |
|----|------|------|
| [`transition.cpp`](examples/33-state/transition.cpp) / [`transition.proof`](examples/33-state/transition.proof) | 状態の遷移 | 取りうる状態の囲いを出ないこと、終端状態から出ないことを証明 |

### 34-raii — 自前の RAII ガード

| 例 | 内容 | 結果 |
|----|------|------|
| [`guard.cpp`](examples/34-raii/guard.cpp) | ファイルを握るガード | `owns` と `frees(owned)` で、どの経路でも手放すことを証明。手で閉じる版は早期 return で解放忘れ。デストラクタの本体も検証し、手放し忘れた版は解放忘れ、2 回手放す版は二重解放 |

### 37-ghost — 仕様のなかだけで使う関数と補題

| 例 | 内容 | 結果 |
|----|------|------|
| [`summation.cpp`](examples/37-ghost/summation.cpp) | 0 から n までの総和 | 漸化式を公理として与え、閉じた式と一致することを帰納法で証明し、ループの不変条件からその両方を使う。1 つずれている版は不変条件の反例 |

### 36-template — テンプレート

| 例 | 内容 | 結果 |
|----|------|------|
| [`generic.cpp`](examples/36-template/generic.cpp) | 関数テンプレートとクラステンプレート | `twice` の契約が int と long の両方の実体に当たる。`Ring<int, 4>` は明示的実体化で API を一通り検証。確かめずに積む版は 5 つ目で範囲外 |

### 46-aliasing — 型を読み替えたアクセス

| 例 | 扱い | 内容 |
|---|---|---|
| [`punning.cpp`](examples/46-aliasing/punning.cpp) | [basic.lval]/11 | `float` のオブジェクトを `int` として読み書きすれば反例。符号だけ違う型としてのアクセスと、`memcpy` でビット列を写す書き方は通る |

### 45-ctor — 構築子が初期化し忘れたメンバ

| 例 | 扱い | 内容 |
|---|---|---|
| [`forgot.cpp`](examples/45-ctor/forgot.cpp) | 初期化し忘れたメンバ | 構築子が書かなかったメンバは未初期化のまま残す。そのまま読んでも、メンバ関数の中で読んでも反例。両方書いた構築子と、あとで代入した場合は何も起きない |

### 44-funcptr — 関数ポインタとメンバ関数ポインタ

| 例 | 扱い | 内容 |
|---|---|---|
| [`dispatch.cpp`](examples/44-funcptr/dispatch.cpp) | 行き先が変数に入る呼び出し | 局所変数・構造体のメンバ・条件で選んだ行き先のいずれでも、指している先の契約で要約する。メンバ関数ポインタも同じ。null の関数ポインタの呼び出しは反例 |

### 43-goto — 構造化されていない制御フロー

| 例 | 扱い | 内容 |
|---|---|---|
| [`jump.cpp`](examples/43-goto/jump.cpp) | `goto` とラベル | 後ろ向きの `goto` で書いたループを、ラベルに付けた不変条件と測度で証明。後始末へ跳ぶイディオムは契約なしで漏れ・二重解放が無いことを示し、跳び先を取り違えた版と代入を飛び越す版はそれぞれ反例 |

### 42-virtual — 仮想呼び出し

| 例 | 内容 | 結果 |
|----|------|------|
| [`shape.cpp`](examples/42-virtual/shape.cpp) | 基底の契約の引き継ぎ | 呼び出し側は基底の契約だけで結果の範囲を証明。契約を満たす派生は通り、負の面積を返す派生は事後条件で反例。多重継承では 2 つめの基底の契約も上書きに届く |

### 41-nonempty — 空でない列・null でないポインタ・0 でない値

| 例 | 内容 | 結果 |
|----|------|------|
| [`head.cpp`](examples/41-nonempty/head.cpp) | 検査を型へ移す | `front` と `back` を事前条件なしで呼び、要素の値まで受け取る。参照を外すところでも割るところでも検査しない。長さを確かめずに作る版は構築の事前条件で反例 |

### 40-union — 共用体

| 例 | 内容 | 結果 |
|----|------|------|
| [`variant.cpp`](examples/40-union/variant.cpp) | 活性なメンバ | 書いたメンバを読む形と、標識の通りに読む形を証明。別のメンバを読む形（type punning）は、活性でないメンバの読み出しとして反例 |

### 39-bitfield — ビットフィールド

| 例 | 内容 | 結果 |
|----|------|------|
| [`flags.cpp`](examples/39-bitfield/flags.cpp) | 幅を指定した欄 | 幅から決まる値域（符号付きなら `-8 ≤ x ≤ 7`）、収まる値を書けばそのまま読めること、記憶域の単位を共有する隣の欄が変わらないこと、収まらない値が切り捨てられることを証明 |

### 38-dependent — 値に依存する型

| 例 | 内容 | 結果 |
|----|------|------|
| [`dependent.cpp`](examples/38-dependent/dependent.cpp) | 精製型と依存対 | ライブラリの型についての契約を 1 行も書かずに証明。`fin<4>` を受け取る `at` は事前条件なしで境界が証明でき、要素の値も呼び出し側へ渡る。範囲を確かめずに `ranged` へ入れる版は構築の事前条件で反例 |

テスト:

```sh
./.venv/bin/python -m unittest tests.test_units     # ClangIR 不要の単体テスト
./.venv/bin/python -m tests.test_examples           # 例を一通り検証する
```

単体テストは ClangIR を必要としない。
壊れる原因の多くは CIR のテキストを読む正規表現と、標準ライブラリのマングル名の照合にあり、どちらも入力が文字列なのでclang なしで確かめられる。
この README のリンクが切れていないこと、例のディレクトリが日英とも一覧に載っていることも、ここで確かめている。
実際に取りこぼしていた形（型の入れ子、libstdc++ の綴り、`new` の変種）を並べてある。

## 検証の意味と限界

証明できたと報告する内容は、事前条件を満たすすべての入力について、

- その関数の中で未定義動作が起きないこと
- 関数が戻るならば事後条件が成り立つこと（部分正当性）

である。
検証が届かなかった箇所がある場合は、反例が無くても「証明しきれていない」と報告し、終了コードも失敗にする。
展開しきれないループと、`try` の catch 節がこれにあたる。
`--emit-llvm` のゲートも、この場合は閉じたままになる。

```
  [未検証] `cir.for` を 8 回展開しても終わらないパスがある。
           `invariant` と `decreases` を与えるか、`unroll` を増やすこと
  → 証明しきれていない（検証が届いていない箇所がある）
```

停止性は `decreases` を書いたループについてだけ証明する。
関数の中のすべてのループに測度を与えた場合に限り、報告が全正当性に変わる。
ループに不変条件も測度も与えずに `unroll` で展開した場合は、展開した回数の範囲でしか検証していないため、その旨を注意として出す。

関数呼び出しは契約に置き換えて扱うため、呼び出し先が正しいことは別途その関数自身を検証して確かめる必要がある。
契約の無い関数を呼んでいる場合は、戻り値を任意の値として扱ったうえで、その旨を注意として出す。

### 原理的に証明できないこと

道具を増やしても埋まらない限界がある。
実装すれば扱えるようになるもの（後述）とは性質が違うので、分けて書く。

#### 活性の性質

スタベーション（どのスレッドもいつかは進む）は証明も反証もできない。
反例が「永遠に順番が回ってこない無限の実行」であり、有限のパスについて述語を解くこの枠組みには、それを示す手立てがない。
「いつかは応答する」「いつかは終わる」といった性質も同じである。
扱うには、公平性の仮定を置いたモデル検査（TLA+、SPIN）か、時相論理の検証器が要る。
別の道具の仕事になる。

デッドロックが扱えてスタベーションが扱えないのは、前者の反例が有限だからである。
「互いに待ち合っている」状態はある時点のスナップショットとして書けるが、「進めないまま時間が過ぎる」は書けない。

なお `std::mutex` は規格上そもそも公平性を保証していないので、ミューテックスを使う限りスタベーションは起こりうる、というのが出発点になる。
この検証器が見ているのは、それを招く構造（ロックを保持したまま待つ、ロックを保持したままの有界でないループ）だけである。

#### 停止性を自動で判定すること

測度を `decreases` に書けばループや再帰が終わることを証明できるが、測度そのものを自動で見つけることはできない。
停止問題が決定不能だからである。
だから測度は人が書く。

#### 保証すべき性質を自動で見つけること

「この関数が何を保証するか」を自動で導くことはできない。
プログラムの非自明な意味的性質を、すべてのプログラムについて判定する手続きは存在しない（Rice の定理）。
だから契約もループ不変条件も人が書く。
検証器にできるのは、書いたものが成り立つかを確かめることだけである。

#### ソルバが必ず答えること

非線形の整数算術は決定不能であり、浮動小数点や量化子を含む問題も一般には重い。
解けなかった場合は「不明」として報告し、証明できたとは言わない。
時間を延ばせば解けることもあれば、延ばしても解けないこともある。

#### 仕様が意図どおりであること

契約を満たすことは証明できるが、その契約が書きたかったことを表しているかは証明できない。
証明が通っても、仕様が間違っていれば誤りは残る。
形式検証で消せるのは「実装が仕様と食い違う」種類の誤りだけで、「仕様が意図と食い違う」種類の誤りは残る。

### 信頼の置きどころ

次のものは証明の対象ではなく、前提である。

| 前提 | 内容 |
|------|------|
| ClangIR | C++ の意味論を正しく反映していること。この検証器は CIR を読んで判断する |
| Z3 | 充足可能性の判定が正しいこと |
| ターゲット環境の記述 | 型の幅・エンディアン・データモデルが正しいこと。CIR のモジュール属性と target triple から導いている |
| 検証器自身 | ここに誤りがないこと。Rattle や CompCert のように、検証器自身を証明の対象にしてはいない |
| 本体の無い関数の契約 | 検証せず仮定として使う。報告に「信頼の置きどころ」として出す |
| メンバに入っているポインタ | 有効な記憶域を指すものとして扱う。引数のポインタは null の場合も調べるが、メンバについては型の不変条件を書く手段がまだ無いため |

### 別のモデルが要るもの

原理的に無理ではないが、この検証器の設計（1つの関数の1つの経路を記号実行する）の外側にある。

- メモリ順序の正しさ（`memory_order_acquire` / `release` の使い分け）。命令の並べ替えと可視性のモデルが要る
- スレッドの交錯そのもの。インターリーブを列挙する必要がある。ロックの検査が成り立っているのは、取得順序の循環・解放漏れ・保護されていないアクセスが、いずれも交錯を列挙しなくても静的に決まる性質だからである
- 優先度の逆転。スケジューラと優先度のモデルが要る
- テンプレートそのもの（実体化していない定義）。ClangIR には実体化したものしか現れないので、証明できるのも実体化したものだけになる。引数の型を `auto` と書けば、契約は実体化したものすべてに当たる（[テンプレートに契約を書くとき](#テンプレートに契約を書くとき)）

### 単に実装していないもの

- 仮想継承（`virtual` を付けた基底。基底の位置が実行時に決まるため、どの表のどの位置かが静的に決まらない）
- バイト列として覗いたときの中身（アクセス自体は許されるものとして通し、読めた値は追わない）
- `throw` のあとの巻き戻し（`throw` までは読み、そこでパスを打ち切る）
- `frees(owned)` を書いていないデストラクタの本体（手放す宣言が無ければ、何を握っていたかが分からない）
- 捕まえた側から見た、例外が飛んだ時点での資源の状態（catch の中は検証するが、資源の持ち主は try に入る前のものを使う）
- `contract_assert`（注釈として表現できないため）
- 同じ型を指すポインタ引数が7つ以上あるときの、別名の組み合わせ（6つまでは調べる）
- 多次元配列の、次元をまたぐポインタ演算（各次元の添字は確かめる）

これらに出会うと `[未対応]` または `[未検証]` と表示して、その関数については証明できたと報告しない。

### 量化子を使うときに気をつけること

`∀` と `∃` は SMT ソルバにとって重い。
整数やビットベクタの範囲では求解が決定可能だが、量化子が入ると一般には決定不能になり、ソルバは「分からない」を返しうる。
この検証器はそれを「証明できた」とは報告せず、不明として数える。

実測した範囲では、次の形が解けなくなる。

- `old` を量化子のもとで使う（`∀ j. a[j] ≡ old (a[j]) + 1`）。記憶域の入口と出口を要素ごとに突き合わせることになり、2 分かけても解けなかった。入口の形を決め打ちして `requires { ∀ j. … → a[j] ≡ 0 }` と書けば 0.3 秒で済む
- 量化子を含む関数を一度の実行でいくつも検証する。式が溜まるにつれて遅くなるので、`--only` で分けるか `--timeout` を延ばす
- 証明義務そのものは解けても、パスに到達できるかどうかの判定が解けないことがある。その場合も「証明できた」とは報告せず、未検証として残す

## 証明支援系（Lean など）との違い

この検証器と Lean のような証明支援系は、自動性と表現力のトレードオフの両端にある。
置き換えの関係ではないので、何が違うのかをここに書いておく。
この節は、表現力を上げるたびに書き換える。

| | proof_cpp | Lean などの証明支援系 |
|---|---|---|
| 論理 | 1 階。決定可能な断片（ビットベクタ・配列・IEEE 754）に、未解釈関数と限定的な量化子を足したもの | 依存型理論。高階も帰納的定義も自由 |
| 証明の作り方 | 検証条件を立てて SMT ソルバに解かせる。人が書くのは契約と、必要なら補題だけ | 人が戦術で組む。自動化は補助 |
| 帰納法 | 添字についてのみ。基底と段階の 2 つに割ってソルバに渡す | 任意の帰納的定義について |
| 証明の成果物 | 検証条件ごとの SMT-LIB2 とマニフェスト。別のソルバで解き直せる（`--emit-proof` / `--recheck`） | 証明項が残り、小さなカーネルで再検査できる |
| 再検査が確かめるもの | ソルバの答えが正しいこと。問いの立て方は確かめられない | 証明が体系の規則に従っていること |
| 検証の対象 | コンパイラが実際に出す ClangIR | その体系で書いた関数か、自分で作ったモデル |
| 失敗の形 | 反例、または「不明」 | 証明が終わらない（人が止まる） |
| 1 関数あたりの手間 | 契約を数行。二分探索の全正当性が 0.65 秒 | 証明を人手で数時間から数日 |

### 表現力の限界がどこにあるか

書けるものと書けないものの境目は、「何について量化できるか」で決まる。
この検証器が量化できるのは、**整数**（と、連続した領域の**添字**）だけである。

| 量化する相手 | 書けるか | 例 |
|--------------|----------|-----|
| 整数 | 書ける | `∀ j. 0 ≤ j × j < n → a[j] ≡ 0`、`lemma … (n : int)` |
| 連続した領域の要素 | 書ける（添字で間接的に） | `∀ j. … → a[j] ≤ a[j + 1]` |
| 記憶域（ポインタそのもの） | 書けない | 「どんな配列についても〜」。述語にして使う場所で展開すれば、その場所についてだけ言える |
| 再帰的なデータ構造 | 書けない | リンクリストの長さ、二分木の高さ |
| 関数・述語 | 書けない | 「述語 P を保つ操作」のような、述語を引数に取る性質 |
| 型 | 書けない | 「任意の T について」。テンプレートは実体化したものだけを扱う |
| 実数 | 書けない | 丸め誤差の上界。浮動小数点は IEEE 754 のビット列として扱う |

量化できる相手が整数だけなので、**不変量に名前を付けて積み上げる**ことはできる（`predicate` / `ghost fn` / `lemma`）が、**構造についての帰納**はできない。
`sorted a n` のような述語は書けても、「ソートの結果が入力の置換になっている」は書けない。
置換であることを言うには、要素の対応づけ（全単射）について量化する必要があるからである。

もうひとつの限界は、量化できる相手ではなく**ソルバが解けるか**にある。

- ビットベクタの非線形算術（`n * (n + 1)` のような積）は、範囲を絞れば解けるが、絞らないとまず解けない。補題と公理を数学の整数として読むのは、この壁を避けるためである
- プログラムの値（ビットベクタ）と数学の整数が混ざる式は、ソルバにとって重い。混ざるのは、仕様のなかだけで使う関数をプログラムの値に当てるところである
- 量化子を含む仮定があると、充足可能性の判定（パスに到達できるか）はまず決まらない。決まらないときは到達するものとして進み、注意として報告する

### 依存型はどこまで書けるか

Lean との差でいちばん大きいのは、論理が依存型理論かどうかである。
ここは「できる・できない」で割り切れないので、3 つに分けて書く。

**精製型（refinement type）の形なら書ける。**
`{ n : int | 0 ≤ n }` や「長さ `n` の配列」のように、値への依存を述語として持つ形である。
[`include/proof/dependent.hpp`](include/proof/dependent.hpp) の `proof::ranged<T, Lo, Hi>` と `proof::fin<N>` がこれにあたり、証明器はこのライブラリを知っている（[値に依存する型を使う](#値に依存する型を使う-proofranged--prooffin)）。
Dafny、F\*、Liquid Haskell、Frama-C はいずれも SMT でこれをやっている。
依存対（Σ 型）も、構造体に不変条件を付ける形で書ける（`proof::sized<T>`）。
依存関数（Π 型）は、引数の値に言及する契約そのものである。

**完全な依存型は自動では閉じない。**
型レベルの計算、帰納的データ型の上の定理、型の等しさの判定が必要になると、型検査に任意の命題の証明が要る。
決定可能な断片の外なので、SMT に投げる形には落ちない。
ここが Lean や Agda で人が証明項を書く理由である。

**C++ 側の制約もある。**
C++ の型は実行時の値に依存できない。
テンプレート実引数に書けるのは定数だけなので、`Vec n` のように長さを型に持つ型を C++ のコードに持たせることはできず、ClangIR にも現れない。
依存型を置けるのは仕様の側だけで、実行時の長さは `proof::sized<T>` のように値として持つしかない。

### 原理的にできないことと、実装していないことの区別

[検証の意味と限界](#検証の意味と限界)に 3 つに分けて書いてある。

- **原理的にできない**（停止性に関する決定不能性、活性、仕様が意図どおりであること）。別の手法に替えても消えない
- **別のモデルが要る**（メモリ順序、スレッドの交錯、優先度の逆転、テンプレートそのもの）。この設計の外側にあるが、設計を変えれば扱える
- **単に実装していない**（仮想継承、仮想関数を指すメンバ関数ポインタなど）。手を動かせば入る

表現力の限界は、このうち 2 番目に属する。
量化できる相手を増やすには、論理をこの決定可能な断片の外へ出すことになり、そのとたんに「人が証明を書く」側へ移る。
どこまでを自動のまま押し広げられるかが、この設計の問いである。

### 証明支援系にできて、この検証器にできないこと

- **構造についての帰納法。** 添字についての帰納は `lemma … by induction` で扱えるが、リストや木の構造に関する帰納は扱えない
- **高階の性質。** 述語を引数に取る述語、関数を値として量化する命題は書けない
- **実数と解析。** 浮動小数点は IEEE 754 のビット列として扱うので、丸め誤差の上界のような解析的な性質は証明できない
- **抽象データ型の精緻化。** 「この C++ の実装は、数学的な集合のこの操作に対応する」という対応づけ（モデルフィールド）を書く手段がない。そのため標準ライブラリを使うコードの事後条件は、具体的な値についての主張どまりになる
- **体系そのものの信頼性。** 証明支援系は証明項をカーネルで再検査するので、信頼する対象が極小である。こちらは SMT ソルバの答えを信じている（下記）

### この検証器にできて、証明支援系に(そのままでは)できないこと

- **C++ の意味論が最初から入っている。** 整数昇格、符号付きの桁あふれ、`memcpy` の重なり禁止、標準ライブラリの事前条件。証明支援系で同じことをするには、まず C++ の意味論を自分で形式化することになる
- **検証の対象がコンパイル結果そのもの。** モデルではなく、LLVM IR へ降りていく ClangIR を読む。「モデルは正しいがコードは違う」という隙間が、ClangIR より下にしか残らない
- **人が証明を書かない。** 契約だけ書けば、ビルドの一段として回る。既存のコードベースに後から入れられるかどうかは、この差で決まる
- **プログラム特有の性質を機械的に拾う。** ロックの取得順序の循環、解放忘れ、イテレータの無効化、寿命切れ、スレッドへ渡した局所変数

### 信頼の基盤の差

証明支援系が信頼するのはカーネルだけである。
この検証器が信頼しているのは、SMT ソルバ、ClangIR、ターゲット環境の記述、標準ライブラリの契約表、そして検証器自身（約 1 万 4 千行の Python）である。
最後のものが弱いのは実証済みで、試しているあいだに偽の証明が通る穴が 8 件出てきた（記号の作り直し、事前条件の評価時点、`old` の読み違いなど）。
5 つのうち 1 つ目は[証明の成果物](#証明の成果物を残す)で外せる。
問いを書き出してしまえば、別のソルバにかけ直せるからである。
残り 4 つは外せない。
とくに検証器自身は、証明項を再検査する小さなカーネルに相当するものを持たないので、ここが証明支援系との信頼の差になる。
`ghost fn` の公理と `proof_assume` も、証明の対象ではなく前提である。
公理は矛盾していないかだけを確かめ、どの公理を置いたかを報告に出す。

## 実装の構成

| ファイル | 役割 |
|----------|------|
| [`cirproof/parse.py`](cirproof/parse.py) | ClangIR のテキスト表現を読む。リージョンの入れ子を木として取り出し、`#cir.annotation` の契約も拾う |
| [`cirproof/cirtypes.py`](cirproof/cirtypes.py) | CIR の型。符号とビット幅を保持する |
| [`cirproof/target.py`](cirproof/target.py) | ターゲット環境と C++ 言語仕様の知識 |
| [`cirproof/spec.py`](cirproof/spec.py) | 仕様ファイルとソース内契約の構文解析 |
| [`cirproof/axioms.py`](cirproof/axioms.py) | 検証の出発点。言語仕様と標準ライブラリについて前提として置いていること（`--list-axioms`） |
| [`cirproof/symexec.py`](cirproof/symexec.py) | 記号実行と検証条件の生成 |
| [`cirproof/dependent.py`](cirproof/dependent.py) | 値に依存する型のライブラリを処理系として知っている。実体ごとに契約を組み立てる |
| [`cirproof/certificate.py`](cirproof/certificate.py) | 証明の成果物。検証条件を SMT-LIB2 として書き出し、解き直す（`--emit-proof` / `--recheck`） |
| [`cirproof/driver.py`](cirproof/driver.py) | Clang の呼び出し、Z3 での充足可能性判定、報告 |

### 検証条件の作り方

関数本体をパスごとに記号実行し、「成り立たなければならない条件」を集める。
各条件について `パス条件 ∧ ¬条件` が充足可能かを Z3 に問い、充足可能ならそのモデルを反例として示す。

ループに不変条件が与えられている場合は、展開せずに次の3つに分解する。

1. ループに最初に到達したとき不変条件が成り立つこと
2. 不変条件と継続条件が成り立つ任意の状態から1反復回すと、不変条件が再び成り立つこと
3. 不変条件と継続条件の否定から、ループ後の状態を得る

2 のために、ループ本体が書き換える記憶域を未知の値へ置き換える。
書き換え先が特定できない場合は、不正確な証明を出さないよう検証を打ち切る。

### 仕様の式の扱い

仕様の式は、桁あふれしない整数として解釈したいので、CIR の値を十分に広いビットベクタへ符号拡張したうえでビットベクタ算術で評価する。
数学的な整数 (Z3 の Int)を使うとビット演算との混在で解けなくなるため、理論をビットベクタに揃えている。

幅の広いビットベクタのままでは除算をソルバが解けないので、除数が記号のときは被演算子を対象の型幅へ縮めてから除算する。
縮めてよいこと（値がその幅に収まること）自体を証明義務として積むため、健全性は保たれる。
除数が定数のときは縮めず、`(a + b) / 2` のような書き方をそのまま扱う。

## ライセンス

MIT License。
[LICENSE](LICENSE) を参照。
