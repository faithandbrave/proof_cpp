"""C++ 標準ライブラリに、あらかじめ契約が付いているものとして扱う。

標準ライブラリの関数は本体が検証対象に入らないため、注釈も契約ファイルも無い。
しかし規格が動作を定めているので、その規定を契約として持っておけば、利用側の
コードを検証できる。ここにはマングル名の照合表を置く。

照合はマングル名の部分一致で行う。実体化された関数名には ABI タグ
(`B11n240000qe17` など) や inline namespace (`St3__1` = `std::__1`) が入り、
標準ライブラリの実装ごとに綴りが変わるためである。

ひとつの項目に複数の操作をまとめるときは、節に書くことがその全部について
成り立つかを確かめる。まとめたまま具体的なことを言うと、片方で嘘になる。
実際に、末尾に足す操作と先頭に足す操作をまとめたまま「末尾の要素が渡した値に
なる」と書き、`push_front` のあとに `back()` を読む形で偽の証明が通った。
読むだけの操作と書き換える操作（`count` と `sort`）、添字の違う操作
（`front` と `back`）、既にある鍵での振る舞いが違う操作（`try_emplace` と
`insert_or_assign`）も同じ理由で分けてある。
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass

from . import spec as spec_mod
from .parse import demangle


@dataclass
class StdEntry:
    """標準ライブラリの1項目。"""

    pattern: re.Pattern[str]
    name: str  # 報告に出す名前
    clauses: list[tuple[str, str]]  # (節の種別, 式のテキスト)
    qualifier: str = ""  # 資源の種別（[単体] / [配列]）
    note: str = ""
    result_label: str = ""  # 戻り値が指す記憶域の呼び名
    unsupported: str = ""  # 空でなければ、検証を打ち切る理由
    # 節の式に `{index}` のような差し込みがあるとき、マングル名から値を作る。
    # `std::get<int, int, double>` の「何番目の選択肢か」のように、実体ごとに
    # 変わる値を契約へ持ち込むために使う。
    fill: Callable[[str], dict[str, str] | None] | None = None


def _entry(
    pattern: str,
    name: str,
    clauses: list[tuple[str, str]],
    note: str = "",
    result_label: str = "",
    qualifier: str = "",
    unsupported: str = "",
    fill: Callable[[str], dict[str, str] | None] | None = None,
) -> StdEntry:
    return StdEntry(
        re.compile(pattern),
        name,
        clauses,
        qualifier,
        note,
        result_label,
        unsupported,
        fill,
    )


def _alternative_index(symbol: str) -> dict[str, str] | None:
    """`std::get<int, int, double>` の「何番目の選択肢か」を読む。

    `std::variant` に対する `std::get` と `std::holds_alternative` は、
    先頭の型引数が問い合わせる型で、続くのが選択肢の並びである。並びの中での
    位置が、その変体が活性かどうかを言うための番号になる。番号が決まらなければ
    None を返し、契約は付けない。
    """
    name = demangle(symbol)
    head, sep, rest = name.partition("<")
    if not sep or not rest.endswith(">"):
        return None
    args = _split_template_args(rest[:-1])
    if len(args) < 2:
        return None
    wanted, alternatives = args[0], args[1:]
    number = wanted.rstrip("ul").rstrip("UL")
    if number.isdigit():
        # `std::get<0>(v)` のように番号で指す形。そのまま使う。
        return {"index": number}
    if alternatives.count(wanted) != 1:
        # 同じ型が二度現れる変体では、型では選択肢を指せない（[variant.get]）。
        return None
    return {"index": str(alternatives.index(wanted))}


_PAIR_GET_INDEX = re.compile(r"3get(?:B\d+[0-9a-z_]+)?ILm(\d+)E")


def _pair_member(symbol: str) -> dict[str, str] | None:
    """`std::get<N>(pair)` が指すメンバの名前。

    組の要素は番号ではなく `first` / `second` という名前で持っているので、
    マングル名の N をその名前へ直す。構造化束縛 (`auto [a, b] = p;`) は
    この `get` を通るため、ここを結ばないと要素の値が呼び出し側で切れる。
    """
    m = _PAIR_GET_INDEX.search(symbol)
    if m is None:
        return None
    return {"member": ("first", "second")[int(m.group(1))] if m.group(1) in ("0", "1") else ""}


_GENERIC_GET_INDEX = re.compile(r"13__generic_get(?:B\d+[0-9a-z_]+)?ILm(\d+)E")


def _generic_get_index(symbol: str) -> dict[str, str] | None:
    """`std::get<T>(variant)` が取り出す選択肢の番号。

    libc++ は `std::get<T>` を `__generic_get<N, ...>` へ落とし、その N が
    選択肢の番号になる。マングル名にそのまま入っているので、そこから読む。
    """
    m = _GENERIC_GET_INDEX.search(symbol)
    return {"index": m.group(1)} if m is not None else None


def _split_template_args(text: str) -> list[str]:
    """テンプレート実引数を、入れ子を見ながら分ける。"""
    out: list[str] = []
    depth = 0
    current: list[str] = []
    for ch in text:
        if ch in "<([":
            depth += 1
        elif ch in ">)]":
            depth -= 1
        if ch == "," and depth == 0:
            out.append("".join(current).strip())
            current = []
            continue
        current.append(ch)
    if "".join(current).strip():
        out.append("".join(current).strip())
    return out


# ロックを扱う型。`lock_guard` / `unique_lock` / `scoped_lock` は、構築で取得し
# 破棄で解放する。CIR では構築が C1/C2、破棄が D0/D1/D2 として現れる。
# libc++ は多くのメンバ関数名に `B11n240000qe23` のような ABI タグを、関数名と
# 引数列のあいだに入れる。末尾を `$` で固定するパターンは、これを飛ばさないと
# 当たらない。
# 名前空間の部分。libc++ は `St3__1`、libstdc++ は `St` か `St7__cxx11`。
# 末尾の `[a-z0-9]+` は型名まで飲み込めるので（`St3__18multimap` の
# `18multi` まで名前空間として読める）、`map` と書いたパターンは
# `multimap` にも当たる。鍵の在否についての契約は multimap / multiset でも
# 正しい（「その鍵を 1 つ以上持っているか」として読めるため）ので、いまは
# そのままにしてある。一意な鍵のときだけ正しい契約を足すときは、型名を
# 長さ付き（`3map` / `8multimap`）で書き分けること。
# 名前空間。libc++ は `St3__1`、古い libstdc++ は `St7__cxx11`。
#
# 中身を `[a-z0-9]+` と書いていたとき、長さ接頭辞を越えて型の名前まで飲み込んで
# いた。`St3__16bitset...` が `3__16bit` ＋ `set` と読まれ、`bitset::count` に
# 連想コンテナの契約が当たっていた。数字と英字を混ぜた形にして、名前へ食い込ま
# ないようにする。
_NS = r"St(?:\d+__(?:\d+|[a-z]+\d*))?"
def _names(*names: str) -> str:
    """名前の並びを、長さ接頭辞つきの選択肢にする。

    Itanium のマングルでは名前の前に文字数が付く。手で数えると間違える。
    実際、`adjacent_difference` を 9、`lexicographical_compare` を 10 と書いて
    2 度続けて外した（どちらも見張りが捕まえた）。数えるのは機械に任せる。
    A name is prefixed with its length in the Itanium mangling; counting by hand
    went wrong twice, so the counting is left to the machine.
    """
    return "(?:" + "|".join(f"{len(name)}{name}" for name in names) + ")"


_TAG = r"(?:B\d+[0-9a-z_]+)?"
# const / volatile / 左辺値参照 / 右辺値参照の修飾。`&&` 修飾は O になる。
_CV = r"[KVRO]*"
# 整数の鍵。Itanium のマングルでは 1 文字で表される（int なら i）。
# 鍵が整数なら、どの鍵を持っているかを値として追える。
_INT_KEY = r"[abcdhijlmnostwxy]"

# 中身の値に付ける名前。`cirproof/symexec.py` の `HELD_VALUE` と揃える。
_HELD = "held"
HELD_CLAUSE = _HELD

_LOCKABLE = r"(?:mutex|timed_mutex|shared_mutex|shared_timed_mutex|__shared_mutex_base)"
_RECURSIVE = r"(?:recursive_mutex|recursive_timed_mutex)"

ENTRIES: list[StdEntry] = [
    # --- std::mutex とその仲間 --------------------------------------------
    _entry(
        rf"^_ZN{_NS}\d*{_LOCKABLE}4lock{_TAG}Ev$",
        "std::mutex::lock",
        [("acquires", "this")],
        "規格はこの呼び出しでロックを取得すると定めている",
    ),
    _entry(
        rf"^_ZN{_NS}\d*{_LOCKABLE}6unlock{_TAG}Ev$",
        "std::mutex::unlock",
        [("releases", "this")],
        "規格は、呼び出し元がロックを保持していることを事前条件としている",
    ),
    # --- 再帰ミューテックス -------------------------------------------------
    # 同じスレッドが段を重ねて取得できる（[thread.mutex.recursive]/2）。
    # 取得した段数だけ unlock を呼ぶ必要がある。
    _entry(
        rf"^_ZN{_NS}\d*{_RECURSIVE}4lock{_TAG}Ev$",
        "std::recursive_mutex::lock",
        [("acquires", "this")],
        "同じスレッドが段を重ねて取得できる",
        "",
        "[再帰]",
    ),
    _entry(
        rf"^_ZN{_NS}\d*{_RECURSIVE}6unlock{_TAG}Ev$",
        "std::recursive_mutex::unlock",
        [("releases", "this")],
        "取得した段数だけ呼ぶ必要がある",
        "",
        "[再帰]",
    ),
    # --- 共有ロック（読み取りロック）----------------------------------------
    # [thread.sharedmutex.requirements]。複数のスレッドが同時に保持できるが、
    # 同じスレッドが重ねて取るのは未定義動作。
    _entry(
        rf"^_ZN{_NS}\d*(?:shared_mutex|shared_timed_mutex|__shared_mutex_base)"
        rf"11lock_shared{_TAG}Ev$",
        "std::shared_mutex::lock_shared",
        [("acquires", "this")],
        "読み取りロックを取得する。解放は unlock_shared で行う",
        "",
        "[共有]",
    ),
    _entry(
        rf"^_ZN{_NS}\d*(?:shared_mutex|shared_timed_mutex|__shared_mutex_base)"
        rf"13unlock_shared{_TAG}Ev$",
        "std::shared_mutex::unlock_shared",
        [("releases", "this")],
        "規格は、呼び出し元が読み取りロックを保持していることを事前条件としている",
        "",
        "[共有]",
    ),
    # --- 取れたかどうかが戻り値で決まる操作 ----------------------------------
    # try_lock は取得できたかどうかが分からないので、どちらの道も仮定できない。
    # 黙って「取らなかった」ことにすると、続く unlock を誤って咎める。
    _entry(
        rf"^_ZN{_NS}\d*(?:{_LOCKABLE}|{_RECURSIVE}|unique_lockI.*E)"
        rf"(?:8try_lock|12try_lock_for|14try_lock_until){_TAG}",
        "std::mutex::try_lock",
        # 取れたかどうかは戻り値で決まる（[thread.mutex.requirements.mutex]）。
        # 片方に決めず、取れた道と取れなかった道の両方を作る。
        [("tries_acquire", "this")],
        "取れたときだけ握る。戻り値を確かめてから unlock すること",
    ),
    _entry(
        rf"^_ZN{_NS}\d*(?:{_LOCKABLE}|{_RECURSIVE}|unique_lockI.*E)"
        rf"15try_lock_shared{_TAG}",
        "std::mutex::try_lock_shared",
        [("tries_acquire", "this")],
        "取れたときだけ握る。戻り値を確かめてから unlock すること",
        "",
        "[共有]",
    ),
    _entry(
        rf"^_ZN{_CV}{_NS}\d*unique_lockI.*E(?:9owns_lock|cvb){_TAG}",
        "std::unique_lock::owns_lock",
        [("returns_pred", "locked this")],
        "握っているかどうかを返す",
    ),
    # unique_lock::release は所有を外すだけで、ロックは解放しない
    # （[thread.lock.unique.mod]）。握っていたロックが返したポインタを指すように
    # しておけば、受け取った側が `unlock()` すれば対応が取れ、しなければ握った
    # ままになる。解放したと記録してしまうと、その握りっぱなしを見逃す。
    _entry(
        rf"^_ZN{_NS}\d*unique_lockI.*E7release{_TAG}Ev$",
        "std::unique_lock::release",
        [("clears", "locked"), ("hands_over", "owned")],
        "ロックを解放せずに所有だけ外す。解放する責任は受け取った側に移る",
    ),
    # --- RAII のロックガード ------------------------------------------------
    # タグ付きの構築は意味が違うので、ふつうの構築より先に照合する。
    # defer_lock はロックを取らず、adopt_lock は既に保持している前提、
    # try_to_lock は取れたかどうかが分からない。
    _entry(
        r"^_ZNSt(?:\d+__[a-z0-9]+)?\d*(?:lock_guard|unique_lock|scoped_lock)I.*C[12].*defer_lock",
        "std::unique_lock（defer_lock）",
        [("owns", "arg1")],
        "構築ではロックを取らない。lock() を呼んだときに取得する",
    ),
    _entry(
        r"^_ZNSt(?:\d+__[a-z0-9]+)?\d*(?:lock_guard|unique_lock|scoped_lock)I.*C[12].*adopt_lock",
        "std::lock_guard（adopt_lock）",
        # すでに取ってあるロックを引き継ぐ。事前条件は「そのミューテックスが
        # 取られていること」なので、`locked` で書く。`held` は optional などが
        # 持っている値の名前で、数である。真偽値として使うと検証器が落ちる。
        # この項目は例のどれからも当たっていなかったため、気づかれなかった。
        [("requires", "locked arg1"), ("owns", "arg1")],
        "すでに保持しているロックを引き継ぐ。持っていないものを引き継ぐと動作は未定義（[thread.lock.guard]）",
    ),
    _entry(
        r"^_ZNSt(?:\d+__[a-z0-9]+)?\d*(?:lock_guard|unique_lock|scoped_lock)I.*C[12].*try_to_lock",
        "std::unique_lock（try_to_lock）",
        # 取れたかどうかは `owns_lock()` で分かる（[thread.lock.unique.cons]）。
        # 片方に決めず、取れた道と取れなかった道の両方を作る。どちらの道かは
        # `locked` の旗で覚えておき、`owns_lock()` がそれを返す。
        [("owns", "arg1"), ("tries_acquire", "arg1")],
        "取れたときだけ握る。owns_lock() を確かめてから触ること",
    ),
    _entry(
        r"^_ZNSt(?:\d+__[a-z0-9]+)?\d*(?:lock_guard|scoped_lock)I.*C[12]",
        "std::lock_guard",
        [("acquires", "arg1"), ("owns", "arg1")],
        "構築でロックを取得し、破棄で解放する",
    ),
    _entry(
        r"^_ZNSt(?:\d+__[a-z0-9]+)?\d*(?:lock_guard|scoped_lock)I.*D[012]",
        "std::lock_guard::~lock_guard",
        [("releases", "owned")],
        "",
    ),
    _entry(
        r"^_ZNSt(?:\d+__[a-z0-9]+)?\d*unique_lockI.*C[12]",
        "std::unique_lock",
        [("acquires", "arg1"), ("owns", "arg1")],
        "構築でロックを取得し、破棄で解放する（defer_lock を渡す形は未対応）",
    ),
    _entry(
        r"^_ZNSt(?:\d+__[a-z0-9]+)?\d*unique_lockI.*D[012]",
        "std::unique_lock::~unique_lock",
        [("releases", "owned")],
        "保持しているときだけ解放する",
    ),
    _entry(
        r"^_ZNSt(?:\d+__[a-z0-9]+)?\d*unique_lockI.*E4lock",
        "std::unique_lock::lock",
        [("acquires", "owned")],
        "握っているミューテックスを取得する",
    ),
    _entry(
        r"^_ZNSt(?:\d+__[a-z0-9]+)?\d*unique_lockI.*E6unlock",
        "std::unique_lock::unlock",
        [("releases", "owned")],
        "",
    ),
    # --- 記憶域の確保と解放 --------------------------------------------------
    _entry(
        r"^_Znw[mj](?:St11align_val_t)?RKSt9nothrow_t$",
        "operator new (nothrow)",
        [("allocates", "result"), ("may_return_null", "result")],
        "失敗すると null を返す（例外は投げない）",
        "new (nothrow) で確保した記憶域",
        "[単体]",
    ),
    _entry(
        r"^_Zna[mj](?:St11align_val_t)?RKSt9nothrow_t$",
        "operator new[] (nothrow)",
        [("allocates", "result"), ("may_return_null", "result")],
        "失敗すると null を返す（例外は投げない）",
        "new[] (nothrow) で確保した記憶域",
        "[配列]",
    ),
    _entry(
        r"^_Znw[mj](?:St11align_val_t)?$",
        "operator new",
        [("allocates", "result")],
        "確保した記憶域は、対応する operator delete で解放する",
        "new で確保した記憶域",
        "[単体]",
    ),
    _entry(
        r"^_Zna[mj](?:St11align_val_t)?$",
        "operator new[]",
        [("allocates", "result")],
        "確保した記憶域は、対応する operator delete[] で解放する",
        "new[] で確保した記憶域",
        "[配列]",
    ),
    _entry(
        r"^_ZdlPv(?:[mj])?(?:St11align_val_t)?(?:RKSt9nothrow_t)?$",
        "operator delete",
        [("frees", "arg0")],
        "",
        "",
        "[単体]",
    ),
    _entry(
        r"^_ZdaPv(?:[mj])?(?:St11align_val_t)?(?:RKSt9nothrow_t)?$",
        "operator delete[]",
        [("frees", "arg0")],
        "",
        "",
        "[配列]",
    ),
    _entry(
        # ポインタを受け取る構築子は、libc++ では enable_if を伴うテンプレート
        # なので、ABI タグのあとにテンプレート引数 `I…E` が挟まる。`C1<タグ>E`
        # だけを見ていると当たらず、握ったことも値を持つことも記録されない。
        # 既定構築（末尾が `Ev`）とムーブ構築（末尾が `OS…`）は当たらない。
        rf"^_ZN{_NS}\d*unique_ptrI(?!.*__(?:tree|hash|bucket|shared)_)"
        rf".*C[12]{_TAG}.*P\w+$",
        "std::unique_ptr",
        [("owns", "arg1"), ("sets", "engaged")],
        "受け取ったポインタを握り、破棄で解放する",
    ),
    # ムーブ構築は、相手の持っていたものを受け取る。等号で結ぶと前の状態との間で
    # 矛盾が起きるので、代入として扱う。
    _entry(
        rf"^_ZN{_NS}\d*unique_ptrI(?!.*__(?:tree|hash|bucket|shared)_)"
        rf".*C[12]{_TAG}EO",
        "std::unique_ptr（ムーブ構築）",
        [("copies", "engaged"), ("copies", HELD_CLAUSE)],
        "相手の持っていたものを受け取る",
    ),
    # 既定構築では何も持たない。参照外しの事前条件が立たないよう区別する。
    _entry(
        # `unique_ptr(nullptr)` も中身を持たない。末尾の `Dn` が
        # `std::nullptr_t` である。
        rf"^_ZN{_NS}\d*unique_ptrI(?!.*__(?:tree|hash|bucket|shared)_)"
        rf".*C[12]{_TAG}(?:I.*)?E(?:v|Dn)$",
        "std::unique_ptr::unique_ptr()",
        [("clears", "engaged")],
        "既定構築では何も指さない",
    ),
    _entry(
        r"^_ZNSt(?:\d+__[a-z0-9]+)?\d*unique_ptrI.*D[012]",
        "std::unique_ptr::~unique_ptr",
        [("frees", "owned")],
        "",
    ),
    _entry(
        rf"^_ZN{_CV}{_NS}\d*unique_ptrI(?!.*__(?:tree|hash|bucket|shared)_).*E(?:de|pt)",
        "std::unique_ptr::operator*",
        # 返すのは中身への参照なので、持っている値と一致する。
        [("requires", "engaged this"), ("ensures", "*result ≡ held this")],
        "空のときの参照外しは未定義動作（[unique.ptr.single.observers]/3）",
    ),
    # ムーブ代入は、相手の状態をそのまま受け取る（相手は空になる）。等号で結ぶと
    # 古い状態との間で矛盾が起きるので、代入として扱う。
    _entry(
        rf"^_ZN{_NS}\d*unique_ptrI(?!.*__(?:tree|hash|bucket|shared)_).*EaS{_TAG}EO",
        "std::unique_ptr::operator= (ムーブ)",
        [
            ("invalidates", "this"),
            ("copies", "engaged"),
            ("copies", HELD_CLAUSE),
        ],
        "相手の持っていたものを受け取る",
    ),
    _entry(
        rf"^_ZN{_CV}{_NS}\d*unique_ptrI(?!.*__(?:tree|hash|bucket|shared)_).*Ecvb",
        "std::unique_ptr::operator bool",
        [("returns_pred", "engaged this")],
        "空かどうかを返す",
    ),
    _entry(
        rf"^_ZN{_NS}\d*unique_ptrI(?!.*__(?:tree|hash|bucket|shared)_).*E7release{_TAG}Ev$",
        "std::unique_ptr::release",
        # 所有だけを手放す。資源は生きたままなので、受け取った側が解放する責任を
        # 負う（[unique.ptr.single.modifiers]）。返したポインタがその資源を指す
        # ようにしておけば、`delete` すれば対応が取れ、しなければ漏れになる。
        [
            ("invalidates", "this"),
            ("clears", "engaged"),
            ("hands_over", "owned"),
        ],
        "所有を手放して生ポインタを返す。解放する責任は受け取った側に移る",
    ),
    # reset は、いま持っているものを解放してから入れ替える
    # （[unique.ptr.single.modifiers]）。そのあと空かどうかは渡したものが null か
    # どうかで決まる。libc++ は引数なしの形も既定実引数でポインタを渡すので、
    # マングル名では見分けられない。旗を立てても下ろしても片方が間違いになるので、
    # ここは推測せずに打ち切る。
    _entry(
        rf"^_ZN{_NS}\d*unique_ptrI(?!.*__(?:tree|hash|bucket|shared)_).*E5reset{_TAG}E",
        "std::unique_ptr::reset",
        # `reset()` と `reset(q)` はマングル名が同じである（既定の引数つきの
        # 関数ひとつだから）。見分けられるのは渡したポインタの値だけなので、
        # それをそのまま条件として置く（[unique.ptr.single.modifiers]）。
        [
            ("invalidates", "this"),
            ("sets_pred", "engaged ≡ (arg1 ≢ nullptr)"),
        ],
        "渡したポインタが null でなければ値を持つ状態になる。元の持ち物は解放"
        "される",
    ),
    # make_unique / make_shared は、必ず値を持つスマートポインタを返す。戻り値は
    # 隠れた第1引数（sret）に構築されるので、そこに旗を立てる。これがないと、
    # 作った直後の参照外しが必ず事前条件違反になる。
    # make_unique and make_shared always return an engaged smart pointer. The
    # return value is built into the hidden first parameter, so the flag goes
    # there. Without this, dereferencing one right after making it always breaks
    # the precondition.
    _entry(
        rf"^_ZN{_NS}\d*11make_unique{_TAG}I(?!.*4typeELi1)",
        "std::make_unique",
        # 引数ひとつで作った場合は、その値で初期化される（[unique.ptr.create]）。
        # unique_ptr は値で返るので、`this` ではなく戻り値に付ける。
        [("sets_result", "engaged"), ("sets_result_value", "*arg0")],
        "必ず値を持つ unique_ptr を返す。引数ひとつならその値で初期化される"
        "（確保に失敗すれば例外）",
    ),
    _entry(
        rf"^_ZN{_NS}\d*11make_shared{_TAG}I",
        "std::make_shared",
        [("sets_result", "engaged")],
        "必ず値を持つ shared_ptr を返す（確保に失敗すれば例外）",
    ),
    _entry(
        # `allocate_shared` は 15 文字。長いあいだ 20 と書いてあり、一度も
        # 当たっていなかった。マングル名の長さ接頭辞は数え違えやすい。
        rf"^_ZN{_NS}\d*15allocate_shared{_TAG}I",
        "std::allocate_shared",
        [("sets_result", "engaged")],
        "必ず値を持つ shared_ptr を返す（確保に失敗すれば例外）",
    ),
    # --- std::future ---------------------------------------------------------
    # `get()` は共有状態を1度しか取り出せない（[futures.unique.future]/15）。
    # 2 度目は未定義動作である。
    # `get()` may be called once ([futures.unique.future]/15); a second call is
    # undefined behaviour.
    _entry(
        rf"^_ZN{_CV}{_NS}\d*(?:future|shared_future|__basic_future)I.*E3get{_TAG}",
        "std::future::get",
        [("requires", "valid this"), ("clears", "valid"), ("blocking", "true")],
        "共有状態は 1 度しか取り出せない。2 度目の get は未定義動作",
    ),
    _entry(
        rf"^_ZNK?{_NS}\d*(?:future|shared_future)I.*E5valid{_TAG}Ev$",
        "std::future::valid",
        [("returns", "valid")],
        "共有状態を持っているかを返す",
    ),
    # promise の構築と値の格納。`set_value` は共有状態へ結果を入れるだけで、
    # future が持っているかどうかは変わらない（[futures.promise]）。契約を
    # 書いておかないと、呼び出し側では「契約の無い関数」として注意が出る。
    _entry(
        rf"^_ZN{_NS}\d*7promiseI.*EC[12]{_TAG}Ev$",
        "std::promise の構築",
        [],
        "共有状態を持つ promise を作る",
    ),
    _entry(
        rf"^_ZN{_NS}\d*7promiseI.*E9set_value",
        "std::promise::set_value",
        [],
        "共有状態へ結果を入れる。future が持っているかどうかは変わらない",
    ),
    _entry(
        rf"^_ZN{_NS}\d*7promiseI.*ED[12]{_TAG}Ev$",
        "std::promise の破棄",
        [],
        "共有状態を手放す。結果を入れていなければ、待っている側に例外が渡る",
    ),
    _entry(
        rf"^_ZN{_NS}\d*7promiseI.*E10get_future{_TAG}Ev$",
        "std::promise::get_future",
        [("sets_result", "valid")],
        "共有状態を持つ future を返す",
    ),
    _entry(
        rf"^_ZN{_NS}\d*5asyncB?{_TAG}I",
        "std::async",
        [("sets_result", "valid")],
        "共有状態を持つ future を返す",
    ),
    # --- shared_ptr / weak_ptr ---------------------------------------------
    # libstdc++ では shared_ptr 自身ではなく基底クラスに実体が出る。
    _entry(
        rf"^_ZN{_CV}{_NS}\d*(?:shared_ptr|__shared_ptr_access)I.*E(?:de|pt)",
        "std::shared_ptr::operator*",
        [("requires", "engaged this")],
        "空のときの参照外しは未定義動作（[util.smartptr.shared.obs]/4）",
    ),
    _entry(
        rf"^_ZN{_CV}{_NS}\d*(?:shared_ptr|__shared_ptr)I.*Ecvb",
        "std::shared_ptr::operator bool",
        [("returns_pred", "engaged this")],
        "空かどうかを返す",
    ),
    _entry(
        rf"^_ZN{_CV}{_NS}\d*(?:shared_ptr|__shared_ptr)I.*E3get{_TAG}Ev$",
        "std::shared_ptr::get",
        [("derives", "this"), ("may_return_null", "result")],
        "返したポインタの寿命は shared_ptr に従う。空なら nullptr を返す",
        "shared_ptr が指す記憶域",
    ),
    _entry(
        rf"^_ZN{_NS}\d*(?:shared_ptr|__shared_ptr)I.*EC[12]{_TAG}Ev$",
        "std::shared_ptr::shared_ptr()",
        [("clears", "engaged")],
        "既定構築では何も指さない",
    ),
    # weak_ptr::lock() は、元が消えていれば空の shared_ptr を返す。
    _entry(
        rf"^_ZN{_CV}{_NS}\d*(?:weak_ptr|__weak_ptr)I.*E4lock{_TAG}Ev$",
        "std::weak_ptr::lock",
        [],
        "元のオブジェクトが消えていれば空の shared_ptr を返す。"
        "持っているかどうかは仮定せず、operator bool で確かめた結果に従う",
    ),
    # --- スレッド -----------------------------------------------------------
    # join も detach もしないまま破棄すると std::terminate が呼ばれる。
    _entry(
        r"^_ZNSt(?:\d+__[a-z0-9]+)?\d*6threadC[12]",
        "std::thread の構築",
        [("acquires", "this"),
            ("starts_thread", "true"),
        ],
        "join か detach をしないまま破棄すると std::terminate が呼ばれる",
        "",
        "[スレッド]",
    ),
    _entry(
        rf"^_ZN{_NS}\d*6thread6detach{_TAG}Ev$",
        "std::thread::detach",
        [("releases", "this")],
        "切り離したスレッドは、この関数を抜けたあとも動き続ける",
        "",
        "[デタッチ]",
    ),
    _entry(
        rf"^_ZN{_NS}\d*6thread(?:4join|6detach)",
        "std::thread::join / detach",
        [("releases", "this")],
        "",
        "",
        "[スレッド]",
    ),
    # --- 待つ操作 -----------------------------------------------------------
    # ロックを保持したまま呼ぶと、他のスレッドの待ち時間がこちらの都合で決まる。
    # スタベーションそのもの（いつかは進む、という活性の性質）は有限の実行では
    # 反証できないが、それを招く構造はここで捉えられる。
    _entry(
        r"^_ZNSt(?:\d+__[a-z0-9]+)?\d*11this_thread9sleep_for|"
        r"^_ZNSt(?:\d+__[a-z0-9]+)?\d*11this_thread11sleep_until",
        "std::this_thread::sleep_for",
        [("blocking", "true")],
        "指定の時間だけ眠る",
    ),
    _entry(
        rf"^_ZN{_NS}\d*6thread4join{_TAG}Ev$",
        "std::thread::join",
        [("releases", "this"), ("blocking", "true")],
        "対象のスレッドが終わるまで待つ",
        "",
        "[スレッド]",
    ),
    _entry(
        rf"^_ZN{_NS}\d*(?:18condition_variable|22condition_variable_any)"
        rf"(?:4wait|8wait_for|10wait_until)",
        "std::condition_variable::wait",
        [("blocking", "true")],
        "通知が来るまで待つ。渡したロックは待っているあいだ手放される",
    ),
    _entry(
        rf"^_ZN{_CV}{_NS}\d*(?:future|shared_future|__basic_future)I.*E"
        rf"(?:4wait|8wait_for|10wait_until){_TAG}",
        "std::future::wait",
        [("blocking", "true")],
        "結果が用意されるまで待つ",
    ),
    _entry(
        r"^fread$|^fwrite$|^fgets$|^fputs$|^fflush$|^fscanf$|^fprintf$|^read$|^write$",
        "ファイル入出力",
        [("blocking", "true")],
        "入出力が終わるまで待つ",
    ),
    # --- C の記憶域の確保と解放 ---------------------------------------------
    # new と違い、失敗すると null を返す。確保した記憶域を delete で解放するのは
    # 取り違えなので、種別を分けておく。
    _entry(
        r"^malloc$|^calloc$|^aligned_alloc$|^valloc$",
        "malloc",
        [("allocates", "result"), ("may_return_null", "result")],
        "失敗すると null を返す。確保した記憶域は free で解放する",
        "malloc で確保した記憶域",
        "[C の記憶域]",
    ),
    # --- 連想コンテナ -------------------------------------------------------
    # map::at は要素が無ければ out_of_range を投げる（[map.access]）。未定義動作
    # ではないので、事前条件にしてはいけない。
    # 鍵が整数なら、どの鍵を持っているかを追える。`contains` で確かめてから
    # `at` を呼ぶ形が、投げないことを示せるようになる。鍵が文字列などのときは
    # 追えないので、下の一般の項目に落ちる（投げうることも言わない）。
    _entry(
        rf"^_ZN{_CV}{_NS}\d*(?:map|flat_map|unordered_map)I{_INT_KEY}.*E2at",
        "std::map::at（整数の鍵）",
        [
            ("throws", "¬ contains this arg1"),
            ("derives", "this"),
            # 鍵に対応づいた値。列では添字から値への対応として使う `elem` を、
            # 連想コンテナでは鍵から値への対応として使う。
            ("ensures", "*result ≡ elem this arg1"),
        ],
        "要素が無ければ out_of_range を投げる。未定義動作ではない",
        "map の要素",
    ),
    _entry(
        rf"^_ZN{_CV}{_NS}\d*(?:map|set|multimap|multiset|flat_map|flat_set|flat_multimap|flat_multiset|unordered_map|unordered_set|unordered_multimap|unordered_multiset)I{_INT_KEY}.*E8contains{_TAG}",
        "std::map::contains（整数の鍵）",
        [("returns_pred", "contains this arg1")],
        "その鍵を持っているかを返す",
    ),
    # `count(k)` は、鍵を持っていれば 0 でない値を返す。`if (m.count(k))` と
    # 書く形が `contains` と同じように効くよう、真偽としてだけ結ぶ。個数その
    # ものは言わない。この項目は multimap / multiset にも当たり、そちらでは
    # 1 とは限らないためである（[map.overview]/1 の「一意な鍵」は map だけ）。
    _entry(
        rf"^_ZN{_CV}{_NS}\d*(?:map|set|multimap|multiset|flat_map|flat_set|flat_multimap|flat_multiset|unordered_map|unordered_set|unordered_multimap|unordered_multiset)I{_INT_KEY}.*E5count{_TAG}",
        "std::map::count（整数の鍵）",
        [("returns_pred", "contains this arg1")],
        "その鍵を持っていれば 0 でない値、持っていなければ 0 を返す"
        "（multimap / multiset にも当たるので、1 とは言わない）",
    ),
    _entry(
        rf"^_ZN{_NS}\d*(?:map|flat_map|unordered_map)I{_INT_KEY}.*Eix",
        "std::map::operator[]（整数の鍵）",
        [("inserts", "arg1"), ("invalidates", "this")],
        "要素が無ければ挿入する（try_emplace(k).first->second と等価）",
        "map の要素",
    ),
    # `try_emplace(k, ...)` と `insert_or_assign(k, ...)` は鍵を先に取るので、
    # どの鍵を入れたかが引数から読める。`insert(pair)` や `emplace(pair)` は
    # 鍵が組の中なので、ここには入らない。
    # `insert_or_assign(k, v)` は、鍵があってもなくても値を v にする。
    # `try_emplace(k, …)` は鍵があれば何もしないので、値については言えない。
    # まとめると、既にある鍵へ try_emplace したときに嘘になる。
    _entry(
        rf"^_ZN{_NS}\d*(?:map|flat_map|unordered_map)I{_INT_KEY}"
        rf".*E16insert_or_assign{_TAG}",
        "std::map::insert_or_assign（整数の鍵）",
        [
            ("inserts", "arg1"),
            ("invalidates", "this"),
            ("ensures", "elem this arg1 ≡ *arg2"),
        ],
        "その鍵を持つようになり、値は渡したものになる",
    ),
    _entry(
        rf"^_ZN{_NS}\d*(?:map|flat_map|unordered_map)I{_INT_KEY}"
        rf".*E11try_emplace{_TAG}",
        "std::map::try_emplace（整数の鍵）",
        [("inserts", "arg1"), ("invalidates", "this")],
        "その鍵を持つようになる。すでにある鍵では何もしないので、値については言えない",
    ),
    # set は値そのものが鍵なので、`insert(k)` で k を持つようになる。
    # map の `insert` は pair を取るので、ここには入らない（鍵を引数から
    # 読めない）。
    _entry(
        rf"^_ZN{_NS}\d*(?:set|unordered_set)I{_INT_KEY}.*E6insert{_TAG}ER[KS]",
        "std::set::insert（整数の鍵）",
        [("inserts", "arg1"), ("invalidates", "this")],
        "その鍵を持つようになる",
    ),
    _entry(
        rf"^_ZN{_NS}\d*(?:map|set|multimap|multiset|flat_map|flat_set|flat_multimap|flat_multiset|unordered_map|unordered_set|unordered_multimap|unordered_multiset)I{_INT_KEY}"
        rf".*E5erase{_TAG}ER",
        "std::map::erase（整数の鍵）",
        [("removes", "arg1"), ("invalidates", "this")],
        "その鍵を取り除く",
    ),
    _entry(
        rf"^_ZN{_CV}{_NS}\d*(?:map|flat_map|unordered_map)I.*E2at",
        "std::map::at",
        [
            ("derives", "this"),
            # 鍵に対応づいた値。列では添字から値への対応として使う `elem` を、
            # 連想コンテナでは鍵から値への対応として使う。
            ("ensures", "*result ≡ elem this arg1"),
        ],
        "要素が無ければ out_of_range を投げる。未定義動作ではない",
        "map の要素",
    ),
    # map::operator[] は要素を挿入する（try_emplace(x).first->second と等価）。
    # 事前条件は無く、要素数が変わる。
    _entry(
        rf"^_ZN{_NS}\d*(?:map|unordered_map)I.*Eix",
        "std::map::operator[]",
        [("derives", "this")],
        "要素が無ければ挿入する。事前条件は無い",
        "map の要素",
    ),
    # find は見つからなければ end() を返す。参照外しの前に end() と比べること。
    # 鍵が整数なら、`find` が終端を返すのは「その鍵を持っていないとき」である。
    # これで `if (it != m.end())` で守った形が通り、守らない形が捕まる。
    _entry(
        rf"^_ZN{_CV}{_NS}\d*(?:map|set|multimap|multiset|flat_map|flat_set|flat_multimap|flat_multiset|unordered_map|unordered_set|unordered_multimap|unordered_multiset)I{_INT_KEY}.*E4find{_TAG}",
        "std::map::find（整数の鍵）",
        [
            ("sets_result_pred", "past_end ≡ ¬ contains this arg1"),
            ("derives", "this"),
        ],
        "見つからなければ end() を返す。鍵を持っているかから、終端かどうかが決まる",
        "map の要素",
    ),
    # 鍵が整数でないときや `lower_bound` のときは、終端かどうかを鍵の在否から
    # 決められない。未知にしておけば、守らない参照外しだけが捕まる。
    _entry(
        rf"^_ZN{_CV}{_NS}\d*(?:map|set|multimap|multiset|flat_map|flat_set|flat_multimap|flat_multiset|unordered_map|unordered_set|unordered_multimap|unordered_multiset)I.*E"
        rf"(?:4find|11lower_bound|11upper_bound){_TAG}",
        "std::map::find / lower_bound",
        [("sets_result_unknown", "past_end"), ("derives", "this")],
        "見つからなければ end() を返す。参照外しの前に end() と比べること",
        "map の要素",
    ),
    _entry(
        rf"^_ZN{_CV}{_NS}\d*(?:map|set|multimap|multiset|flat_map|flat_set|flat_multimap|flat_multiset|unordered_map|unordered_set|unordered_multimap|unordered_multiset)I.*E"
        rf"(?:8contains|5count){_TAG}",
        "std::map::contains / count",
        [("derives", "this")],
        "その鍵を持っているかを返す",
    ),
    # --- std::atomic --------------------------------------------------------
    # [intro.races]/17 はデータ競合を「少なくとも一方がアトミックでない」2 つの
    # 操作としている。アトミックな操作どうしは競合しないので、guarded_by を
    # 付けた記憶域でも、ロックを持たずに触ってよい。
    # libstdc++ も libc++ も、実体は基底の __atomic_base に出る。
    _entry(
        rf"^_ZN{_CV}{_NS}\d*(?:atomic|atomic_ref|__atomic_base)"
        r"[I<].*(?:4load|5store|8exchange|9fetch_add|9fetch_sub|9fetch_and|8fetch_or"
        r"|9fetch_xor|23compare_exchange_strong|21compare_exchange_weak|aS|cv)"
        # 実装内部のヘルパ。--all で検証対象に入ったときのために見ておく。
        rf"|^_ZN{_CV}{_NS}\d*__cxx_atomic_\w+",
        "std::atomic の操作",
        [],
        "アトミックな操作どうしはデータ競合を起こさないので、ロックは要らない",
        "",
        "[アトミック]",
    ),
    # --- <cstring> ----------------------------------------------------------
    # ISO C 7.26.2.1: memcpy は領域が重なると未定義。重なってよいのは memmove だけ
    # （7.26.2.2）。大きさはバイトで受け取るので `bytes` で範囲に直す。
    _entry(
        r"^_?memcpy$|^__memcpy_chk$",
        "memcpy",
        [
            ("requires", "arg0 ≢ nullptr × arg1 ≢ nullptr"),
            ("requires", "separated (bytes arg0 arg2) (bytes arg1 arg2)"),
            ("modifies", "arg0[0 .. arg2 - 1]"),
        ],
        "コピー元とコピー先が重なっていると未定義動作。重なるなら memmove を使う",
    ),
    _entry(
        r"^_?memmove$|^__memmove_chk$",
        "memmove",
        [
            ("requires", "arg0 ≢ nullptr × arg1 ≢ nullptr"),
            ("modifies", "arg0[0 .. arg2 - 1]"),
        ],
        "memcpy と違い、領域が重なっていてもよい",
    ),
    # memset はここに置かない。ClangIR が `cir.libc.memset` へ落とすので、
    # この表には届かない。届かない契約を置いておくと、効いているつもりで
    # 中身が間違っていても気づけない（`std::lock_guard（adopt_lock）` が
    # 実際にそうなっていた）。書き込み先と長さの検査は symexec の
    # `op_cir_libc_memset` にある。
    _entry(
        r"^_?memcmp$",
        "memcmp",
        [
            ("requires", "arg0 ≢ nullptr × arg1 ≢ nullptr"),
            # 読む側にも長さの制限が要る。書く側（memcpy）は組み込みの扱いで
            # 範囲外を捕まえるが、読むだけの関数にはそれが無い。
            ("requires", "arg2 ≤ bytes_of arg0 × arg2 ≤ bytes_of arg1"),
        ],
        "どちらも長さぶんが読めること。越えて読むと動作は未定義（ISO C 7.26.4.1）",
        "",
    ),
    # --- C の文字列関数 -----------------------------------------------------
    # 読むだけの関数は、終端の位置を知らなくても扱える。null を渡すのが未定義動作
    # であることと、戻り値が元の領域を指すことは言える（ISO C 7.26.4、7.26.5）。
    #
    # C++ では、`const char*` を渡すと `const char*` を返す多重定義が被さって
    # いて、`_Z6strchrB…` のようなマングル名で現れる。C の名前だけを見ていると、
    # その外側が契約の無い関数になり、呼び出し側は何も言えなくなる。
    _entry(
        r"^_?(?:strcmp|strncmp|strcoll)$",
        "strcmp",
        [("nul_terminated", "arg0"), ("nul_terminated", "arg1"), ("requires", "arg0 ≢ nullptr × arg1 ≢ nullptr")],
        "null を渡すのは未定義動作。戻り値の符号までは追わない",
    ),
    _entry(
        r"^_?(?:strchr|strrchr|strstr|strpbrk)$"
        r"|^_Z\d+(?:strchr|strrchr|strstr|strpbrk)[A-Za-z0-9_]*",
        "strchr",
        [("nul_terminated", "arg0"),
            ("requires", "arg0 ≢ nullptr"),
            ("derives", "arg0"),
            ("may_return_null", "result"),
        ],
        "見つからなければ null を返す。参照外しの前に確かめること",
    ),
    _entry(
        r"^_?(?:strdup|strndup)$",
        "strdup",
        [("nul_terminated", "arg0"), ("requires", "arg0 ≢ nullptr"), ("allocates", "result"),
         ("may_return_null", "result")],
        "確保して複製を返す。free で解放する。終端されていない領域を渡すと動作は未定義",
        "strdup で確保した記憶域",
        "[C の記憶域]",
    ),
    # 長さを渡す形は、書き込む範囲が引数から決まる。memcpy と同じように扱える
    # （ISO C 7.26.2.4、7.26.3.2）。重なった領域へのコピーは未定義動作である。
    _entry(
        r"^_?(?:strncpy|strncat)$|^__str(?:ncpy|ncat)_chk$",
        "strncpy",
        [
            ("requires", "arg0 ≢ nullptr × arg1 ≢ nullptr"),
            ("requires", "separated (bytes arg0 arg2) (bytes arg1 arg2)"),
            # 書き込む範囲が領域に収まること。`modifies` を書くだけでは境界の
            # 検査にならない。memcpy は組み込みの扱いで捕まえているが、こちらは
            # 契約だけなので、ここで言わないと越えても通る。
            ("requires", "arg2 ≤ bytes_of arg0"),
            ("modifies", "arg0[0 .. arg2 - 1]"),
        ],
        "書き込む範囲は長さで決まる。重なっていると未定義動作",
    ),
    # strlen は、最初の 0 バイトの位置そのものを返す（ISO C 7.26.6.3）。その
    # 位置は定数の初期値から分かることがあり、書き込みのたびに捨てられる。
    # 分からないときは未知の値を返すだけなので、黙って通しても嘘にはならない。
    # 個数で区切るアルゴリズム。終端ではなく個数で触る範囲が決まるので、その
    # 個数が領域に収まっていることを見る。大きさの分からないポインタでは、
    # 確かめていないことを報告する（事前条件にすると必ず落ちる）。
    _entry(
        rf"^_ZN{_NS}\d*6fill_n{_TAG}I",
        "std::fill_n",
        [
            ("counted_range", "arg0 arg1"),
            ("writes_elements", "true"),
        ],
        "先頭から個数ぶんを埋める",
    ),
    _entry(
        rf"^_ZN{_NS}\d*10generate_n{_TAG}I",
        "std::generate_n",
        [
            ("counted_range", "arg0 arg1"),
            ("writes_elements", "true"),
        ],
        "先頭から個数ぶんを作って入れる",
    ),
    _entry(
        rf"^_ZN{_NS}\d*uninitialized_"
        rf"(?:fill_n|copy_n|value_construct_n|default_construct_n)"
        rf"{_TAG}I",
        "std::uninitialized_fill_n など",
        [
            ("counted_range", "arg0 arg1"),
            ("writes_elements", "true"),
        ],
        "まだ構築していない記憶域に、先頭から個数ぶんを作る",
    ),
    _entry(
        rf"^_ZN{_NS}\d*6copy_n{_TAG}I",
        "std::copy_n",
        [
            ("counted_range", "arg0 arg1"),
            ("counted_range", "arg2 arg1"),
            ("writes_elements", "true"),
        ],
        "先頭から個数ぶんを写す",
    ),
    # `std::initializer_list` の先頭と終端。空なら先頭は終端と同じで、参照外し
    # は未定義動作になる。`std` の直下（inline 名前空間に入らない）ので、綴りは
    # `St16initializer_list` である。
    _entry(
        rf"^_ZN{_CV}St\d*initializer_listI.*E(?:5begin|3end){_TAG}",
        "std::initializer_list::begin / end",
        # 生のポインタを返すので、`past_end` の旗を付けても参照外しのところで
        # 見る場所が無い（78-found）。付けるだけなら害はないが、戻り値に指す先を
        # 与えないまま旗だけ置くと、範囲 for が「未初期化のポインタを読んでいる」
        # と咎められる。旗は置かず、どこから出たかだけを言う。
        [("derives", "this")],
        "その列から出たポインタを返す。空なら先頭と終端が同じになる",
    ),
    _entry(
        rf"^_ZN{_CV}St\d*initializer_listI.*E4size{_TAG}",
        "std::initializer_list::size",
        [("counts", "size")],
        "要素数を返す",
    ),
    # `std::chrono::duration` の構築と取り出し。時間の長さを持つだけで、
    # 状態は変わらない。置かないと、`sleep_for` などへ渡す呼び出しで
    # 「契約の無い関数」の注意が出る。
    _entry(
        rf"^_ZN{_CV}{_NS}\d*chrono\d*(?:duration|time_point)I",
        "std::chrono::duration / time_point",
        [],
        "時間の長さと時刻。状態は持たない",
    ),
    # `std::string s = "abc";` のように、終端つきの文字列から作る形。終端まで
    # 読むので、列の中に終端が無ければ領域の外まで読む。長さは終端の位置に
    # なる（[string.cons]）。
    _entry(
        rf"^_ZN{_NS}\d*basic_stringI.*C[12]{_TAG}?(?:I.*)?EPK[chwDs]",
        "std::string の構築（終端つきの文字列から）",
        [
            ("requires", "arg1 ≢ nullptr"),
            ("nul_terminated", "arg1"),
            ("resizes", "nul arg1"),
        ],
        "終端までを写す。長さは終端の位置になる",
    ),
    # 正規表現そのもの。組み立てと照合の内側は、状態を変えない受け皿として
    # 置く。置かないと、呼び出し側で「契約の無い関数」の注意が出る。
    _entry(
        rf"^_ZN{_CV}{_NS}\d*(?:basic_regex|regex_traits|sub_match)I",
        "std::basic_regex / regex_traits / sub_match",
        [],
        "正規表現そのものと、その部品",
    ),
    # `directory_iterator` どうしの比較。終端と等しければ終端である。イテレータ
    # の比較と同じ読み方をするが、綴りが `__fs` の下なので別に書く。
    _entry(
        r"^_ZNSt\d+__\d+4__fs\d+filesystem(?:eq|ne)",
        "directory_iterator の比較",
        [
            ("ensures", "(past_end arg0 × past_end arg1) → result"),
            ("ensures", "result → (past_end arg0 ≡ past_end arg1)"),
        ],
        "終端と等しければ終端である",
    ),
    # `std::filesystem::directory_iterator` の参照外し。終端のものには適用でき
    # ない（[fs.dir.itr.members] の Preconditions）。既定で構築したものが終端で、
    # パスから作ったものは終端かどうか分からない（空のディレクトリなら終端）。
    #
    # libc++ は filesystem を `St3__14__fs10filesystem` の下に置くので、`_NS`
    # では届かない。綴りをそのまま書く。
    _entry(
        rf"^_ZN{_CV}St\d+__\d+4__fs\d+filesystem\d+directory_iterator"
        r"(?:de|pt|13__dereference)",
        "std::filesystem::directory_iterator の参照外し",
        [("requires", "¬ past_end this")],
        "終端のものを参照外しするのは未定義動作",
    ),
    _entry(
        r"^_ZNSt\d+__\d+4__fs\d+filesystem\d+directory_iteratorC[12]"
        r"(?:B\d+[0-9a-z_]+)?Ev$",
        "std::filesystem::directory_iterator の既定構築",
        [("sets", "past_end")],
        "既定で構築したものが終端である",
    ),
    _entry(
        r"^_ZNSt\d+__\d+4__fs\d+filesystem\d+directory_iteratorC[12]"
        r"(?:B\d+[0-9a-z_]+)?ERK",
        "std::filesystem::directory_iterator の構築（パスから）",
        [("forgets", "past_end")],
        "空のディレクトリなら終端になる。終端かどうかは分からない",
    ),
    _entry(
        rf"^_ZN{_CV}St\d+__\d+4__fs\d+filesystem\d+(?:path|directory_entry)",
        "std::filesystem::path / directory_entry",
        [],
        "パスとディレクトリの項目。状態は持たない",
    ),
    # `std::match_results` から結果を取り出すには、先に照合していなければ
    # ならない（[re.results.acc] の Preconditions: `ready() == true`）。
    # 既定で構築したものは未準備で、そこから取り出すのは未定義動作である。
    _entry(
        rf"^_ZN{_CV}{_NS}\d*match_resultsI.*E"
        rf"(?:3str|8position|6length|2ix|6prefix|6suffix|5begin|3end){_TAG}",
        "std::match_results から取り出す",
        [("requires", "engaged this")],
        "先に照合していないと未定義動作（ready() が false のとき）",
    ),
    _entry(
        rf"^_ZN{_CV}{_NS}\d*match_resultsI.*E5ready{_TAG}",
        "std::match_results::ready",
        [("returns_pred", "engaged this")],
        "照合済みかどうかを返す",
    ),
    _entry(
        rf"^_ZN{_NS}\d*match_resultsI.*EC[12]{_TAG}?E",
        "std::match_results の構築",
        [("clears", "engaged")],
        "まだ照合していない",
    ),
    # 照合すると、渡した `match_results` が使える状態になる。見つからなかった
    # ときも ready にはなる（[re.alg.search]）。
    _entry(
        rf"^_ZN{_NS}\d*(?:12regex_search|11regex_match){_TAG}I",
        "std::regex_search / regex_match",
        [("sets_arg", "arg1 engaged")],
        "照合すると、渡した match_results が使える状態になる",
    ),
    # `std::function` の呼び出し。空のものを呼ぶと `bad_function_call` を投げる
    # （[func.wrap.func.inv]）。未定義動作ではないので、投げないと宣言した関数
    # からの呼び出しだけが咎められる。
    _entry(
        rf"^_ZN{_CV}{_NS}\d*functionI.*Ecl{_TAG}",
        "std::function の呼び出し",
        [("throws", "¬ engaged this")],
        "空のものを呼ぶと bad_function_call を投げる（未定義動作ではない）",
    ),
    _entry(
        rf"^_ZN{_CV}{_NS}\d*functionI.*Ecvb{_TAG}",
        "std::function::operator bool",
        [("returns_pred", "engaged this")],
        "中身を持っているかを返す",
    ),
    # 中身を入れずに作る形と、入れて作る形。
    _entry(
        rf"^_ZN{_NS}\d*functionI.*EC[12]{_TAG}?Ev$",
        "std::function の既定構築",
        [("clears", "engaged")],
        "中身を持たない",
    ),
    _entry(
        rf"^_ZN{_NS}\d*functionI.*EC[12]{_TAG}I",
        "std::function の構築（呼べるものから）",
        [("sets", "engaged")],
        "渡したものを持つ",
    ),
    # 内側の実装（`__function::__value_func`）。`std::function` の側で見ている
    # ので、こちらは状態を変えない受け皿として置く。
    _entry(
        rf"^_ZN{_CV}{_NS}\d*__function\d*__value_funcI",
        "std::function の内側",
        [],
        "`std::function` が中身を持つための入れ物",
    ),
    # `std::valarray` の添字。範囲外は未定義動作である（[valarray.access]）。
    # 大きさは構築のときの引数で決まる。
    _entry(
        rf"^_ZN{_CV}{_NS}\d*valarrayI.*Eix{_TAG}",
        "std::valarray::operator[]",
        [("requires", "0 ≤ arg1 × arg1 < size this")],
        "範囲外の添字は未定義動作",
    ),
    _entry(
        rf"^_ZN{_NS}\d*valarrayI.*EC[12]{_TAG}?E[jmy]$",
        "std::valarray の構築（大きさから）",
        [("resizes", "arg1")],
        "渡した大きさの要素を持つ",
    ),
    _entry(
        rf"^_ZN{_CV}{_NS}\d*valarrayI.*E4size{_TAG}",
        "std::valarray::size",
        [("counts", "size")],
        "要素数を返す",
    ),
    _entry(
        rf"^_ZN{_NS}\d*valarrayI.*E(?:D[12]|7__clear){_TAG}?E",
        "std::valarray の破棄",
        [("invalidates", "this")],
        "持っている記憶域を手放す",
    ),
    # ビットへの参照（`__bit_reference`）。`b[i]` が返す代理オブジェクトで、
    # 真偽値への変換と代入がここを通る。範囲の検査は添字のところで済んでいる。
    _entry(
        rf"^_ZN{_CV}{_NS}\d*__bit_(?:reference|const_reference)I",
        "ビットへの参照",
        [],
        "`b[i]` が返す代理オブジェクト。読み書きしても状態は変わらない",
    ),
    # `std::bitset` の構築。
    _entry(
        rf"^_ZN{_NS}\d*bitsetI.*EC[12]{_TAG}",
        "std::bitset の構築",
        [],
        "すべてのビットを 0 にする（数から作る形は、その数のビットを立てる）",
    ),
    # `std::bitset` の添字。範囲外は未定義動作である（[bitset.members]/Preconditions）。
    # 大きさは型に書いてあるので、`size this` として読める。`test` は範囲外で
    # out_of_range を投げるので、未定義動作ではない。
    _entry(
        rf"^_ZN{_CV}{_NS}\d*bitsetI.*E(?:ix|at){_TAG}",
        "std::bitset::operator[]",
        [("requires", "0 ≤ arg1 × arg1 < size this")],
        "範囲外の添字は未定義動作",
    ),
    _entry(
        rf"^_ZN{_NS}\d*bitsetI.*E(?:3set|5reset|4flip){_TAG}E[jmy]",
        "std::bitset::set（位置を指定）",
        [("throws", "¬ (arg1 < size this)")],
        "位置を指定する形は、範囲外で out_of_range を投げる（未定義動作ではない）",
    ),
    _entry(
        rf"^_ZN{_CV}{_NS}\d*bitsetI.*E4test{_TAG}",
        "std::bitset::test",
        [("throws", "¬ (arg1 < size this)")],
        "範囲外では out_of_range を投げる（未定義動作ではない）",
    ),
    _entry(
        rf"^_ZN{_CV}{_NS}\d*bitsetI.*E(?:4size|5count){_TAG}",
        "std::bitset::size / count",
        [("counts", "size")],
        "ビットの数を返す",
    ),
    # memchr は長さぶんのバイトを読む（見つかればそこで止まる）。終端は見ない
    # ので、長さが領域に収まっていることが要る（ISO C 7.26.5.1）。
    _entry(
        r"^_?memchr$|^_?memrchr$"
        r"|^_Z\d+(?:memchr|memrchr)[A-Za-z0-9_$]*",
        "memchr",
        [
            ("requires", "arg0 ≢ nullptr"),
            ("requires", "arg2 ≤ bytes_of arg0"),
            ("derives", "arg0"),
            ("may_return_null", "result"),
        ],
        "長さぶんのバイトから探す。見つからなければ null を返す",
    ),
    # strnlen は長さを越えて調べない（POSIX）。終端の無い領域のためにある関数
    # なので、終端は求めない。求めるのは「長さぶんが読める」ことのほうである。
    # 以前は `nul_terminated` を置いていたが、終端が領域の外にあると言い切れる
    # とき（まさに本来の使い方）に咎めることになる。
    _entry(
        r"^_?strnlen$|^_?strnlen_s$",
        "strnlen",
        [("requires", "arg0 ≢ nullptr"), ("requires", "arg1 ≤ bytes_of arg0")],
        "長さを越えては調べない。終端が無くてもよい",
    ),
    _entry(
        r"^_?strlen$|^_Z\d+strlen[A-Za-z0-9_]*",
        "strlen",
        [("nul_terminated", "arg0"), ("requires", "arg0 ≢ nullptr"), ("counts", "nul")],
        "最初の 0 バイトまでの長さを返す",
    ),
    # strcpy は、コピー元の終端までを書き込む（ISO C 7.26.2.3）。終端の位置が
    # 分かれば、書き込む範囲も、収まるかどうかも言える。分からなければ範囲が
    # 記号のままになり、収まることを示せないので反例が出る——黙って通すより
    # そのほうがよい。重なった領域へのコピーは未定義動作である。
    _entry(
        r"^_?strcpy$|^__strcpy_chk$",
        "strcpy",
        [("nul_terminated", "arg1"),
            ("requires", "arg0 ≢ nullptr × arg1 ≢ nullptr"),
            ("requires", "nul arg1 < size arg0"),
            ("requires", "separated (bytes arg0 (nul arg1 + 1)) (bytes arg1 (nul arg1 + 1))"),
            ("modifies", "arg0[0 .. nul arg1]"),
            ("ensures", "nul arg0 ≡ nul arg1"),
        ],
        "コピー元の終端までを書き込む。収まらなければ範囲外、重なっていると未定義動作",
    ),
    # strcat は、コピー先の終端から先に書き込む（ISO C 7.26.3.1）。両方の終端の
    # 位置が分かれば、書き込む範囲も、収まるかどうかも言える。写し終えたあとの
    # 終端は、元の終端にコピー元の長さを足した位置になる。
    _entry(
        r"^_?strcat$|^__strcat_chk$",
        "strcat",
        [("nul_terminated", "arg0"), ("nul_terminated", "arg1"),
            ("requires", "arg0 ≢ nullptr × arg1 ≢ nullptr"),
            ("requires", "nul arg0 + nul arg1 < size arg0"),
            ("modifies", "arg0[nul arg0 .. nul arg0 + nul arg1]"),
            ("ensures", "nul arg0 ≡ old (nul arg0) + nul arg1"),
        ],
        "コピー先の終端から先に書き込む。収まらなければ範囲外",
    ),
    _entry(
        r"^free$",
        "free",
        [("frees", "arg0")],
        "",
        "",
        "[C の記憶域]",
    ),
    _entry(
        r"^realloc$|^reallocf$",
        "realloc",
        # 成功したときだけ元の記憶域が解放され、新しい記憶域が返る。失敗すれば
        # null を返し、元の記憶域はそのまま残る（[c.malloc]）。両方の道を作り、
        # 失敗した道では解放しなかったことにする。
        [
            ("allocates", "result"),
            ("may_return_null", "result"),
            ("frees", "arg0"),
        ],
        "成功すると元の記憶域を解放して新しい記憶域を返す。失敗すると null を"
        "返し、元の記憶域はそのまま残る",
        "realloc で確保した記憶域",
        "[C の記憶域]",
    ),
    # --- C のファイル操作 ---------------------------------------------------
    _entry(
        r"^fopen$|^freopen$|^tmpfile$",
        "fopen",
        [("allocates", "result"), ("may_return_null", "result")],
        "失敗すると null を返す。開いたファイルは fclose で閉じる",
        "fopen で開いたファイル",
        "[ファイル]",
    ),
    _entry(
        r"^fclose$",
        "fclose",
        [("frees", "arg0")],
        "",
        "",
        "[ファイル]",
    ),
    # --- std::optional / std::expected の有効性 -----------------------------
    # 値を持つかどうかを `engaged` という状態で表す。`operator*` は値を持たない
    # ときの動作が未定義で、`value()` は例外を投げる（こちらは定義された動作）。
    _entry(
        rf"^_ZN{_CV}{_NS}\d*(?:optional|expected|__optional_storage_base)I.*E(?:cvb|9has_value)",
        "std::optional::has_value",
        [("returns", "engaged")],
        "値を持つかどうかを返す",
    ),
    _entry(
        rf"^_ZN{_CV}{_NS}\d*(?:optional|expected)I.*Ede",
        "std::optional::operator*",
        # 返すのは中身への参照なので、持っている値と一致する。
        [("requires", "engaged this"), ("ensures", "*result ≡ held this")],
        "値を持たないときの参照外しは未定義動作",
    ),
    _entry(
        rf"^_ZN{_CV}{_NS}\d*(?:optional|expected)I.*Ept",
        "std::optional::operator->",
        [("requires", "engaged this")],
        "値を持たないときの参照外しは未定義動作",
    ),
    _entry(
        rf"^_ZN{_NS}\d*(?:optional|expected)I.*EC[12]{_TAG}Ev$",
        "std::optional::optional()",
        [("clears", "engaged")],
        "値を持たない状態で構築する",
    ),
    # `reset` は libc++ では内部の基底クラス（`__optional_destruct_base`）に
    # 置かれている。`has_value` が `__optional_storage_base` に当たるのと同じで、
    # そちらも見ないと、空にしたあとに「値を持たない」が言えない。
    _entry(
        r"^_ZNSt(?:\d+__[a-z0-9]+)?\d*"
        r"(?:optional|__optional_destruct_base)I.*E5reset",
        "std::optional::reset",
        [("clears", "engaged")],
        "値を持たない状態にする",
    ),
    # 値を持たなくする操作を先に照合する。
    _entry(
        r"^_ZNSt(?:\d+__[a-z0-9]+)?\d*optionalI.*E(?:aS|C[12]).*nullopt",
        "std::optional（nullopt）",
        [("clears", "engaged")],
        "値を持たない状態にする",
    ),
    _entry(
        r"^_ZNSt(?:\d+__[a-z0-9]+)?\d*optionalI.*EaS",
        "std::optional::operator=",
        # 代入は optional どうしで行われる（`o = 7` も、7 から作った一時
        # オブジェクトからの代入になる）。無条件に「値を持つ」としてしまうと、
        # 空の optional を代入したあとの参照外しを見逃す。相手の状態をそのまま
        # 受け取る。
        [("invalidates", "this"), ("copies", "engaged"), ("copies", "held")],
        "値を代入すると、値を持つ状態になる",
    ),
    _entry(
        r"^_ZNSt(?:\d+__[a-z0-9]+)?\d*optionalI.*EC[12]",
        "std::optional の構築",
        # 持っている値も覚える。呼び出しのたびにいったん捨てられるので、ここで
        # 置き直したものだけが残る。
        [("sets", "engaged"), ("ensures", "held this ≡ *arg1")],
        "値から構築すると、その値を持つ状態になる",
    ),
    _entry(
        rf"^_ZN?{_NS}\d*13make_optional",
        "std::make_optional",
        # 値を持った optional を返す自由関数なので、旗は戻り値に付ける。
        # `sets { engaged }` は `this` の旗を立てる節で、この関数には `this` が
        # 無い。正規表現が当たっていなかったため、この取り違えは一度も表に
        # 出ていなかった。
        [("sets_result", "engaged")],
        "値を持った optional を返す",
    ),
    # コピー構築・ムーブ構築。要素数は相手と同じになる（[container.reqmts]）。
    # 代入と同じく、結んでおかないと別々の未知になる。
    _entry(
        rf"^_ZN{_NS}\d*(?:vector|basic_string|deque|list|forward_list"
        rf"|map|set|multimap|multiset|flat_map|flat_set|flat_multimap|flat_multiset|unordered_map|unordered_set|unordered_multimap|unordered_multiset)I.*C[12]{_TAG}E[RO]K?S",
        "コンテナのコピー構築",
        [("copies", "size")],
        "相手と同じ要素数になる",
    ),
    # assign(n, v) は、要素数を n にする（[sequence.reqmts]）。
    # 文字列の `assign(n, c)` は文字を値で取る。コンテナのほうは要素を参照で
    # 取るので、同じ項目で `*arg2` と書くと文字列で止まる。`push_back` と
    # まったく同じ取り違えなので、見つけ次第こちらも分けた。
    _entry(
        rf"^_ZN{_NS}\d*basic_stringI.*E6assign{_TAG}Em",
        "std::string::assign",
        [
            ("invalidates", "this"),
            ("resizes", "arg1"),
            ("ensures", "∀ j. 0 ≤ j × j < size this → elem this j ≡ arg2"),
        ],
        "文字数を、渡した個数にする。取り出してあった参照やイテレータは無効になる",
    ),
    _entry(
        rf"^_ZN{_NS}\d*(?:vector|basic_string|deque|list|forward_list)I.*E6assign"
        rf"{_TAG}Em",
        "std::vector::assign",
        [
            ("invalidates", "this"),
            ("resizes", "arg1"),
            # 全要素が同じ値になる。捨てたあとに置き直す形なので、書き忘れても
            # 嘘にはならない。
            ("ensures", "∀ j. 0 ≤ j × j < size this → elem this j ≡ *arg2"),
        ],
        "要素数を、渡した個数にする。取り出してあった参照やイテレータは無効になる",
    ),
    # コンテナの破棄。自分の持ち物を手放すだけで、ほかのオブジェクトには触れ
    # ない。契約が無いと「何をするか分からない関数」として扱われ、局所の列を
    # 1 つ捨てただけで、呼び出し側が引数について知っていたことまで消える。
    _entry(
        rf"^_ZN{_NS}\d*(?:vector|basic_string|deque|list|forward_list"
        rf"|map|set|multimap|multiset|flat_map|flat_set|flat_multimap|flat_multiset|unordered_map|unordered_set|unordered_multimap|unordered_multiset)I.*D[0-2]{_TAG}Ev$",
        "コンテナの破棄",
        [("invalidates", "this")],
        "自分の持ち物を手放す。取り出してあった参照やイテレータは無効になる",
    ),
    # コンテナどうしの代入。要素数は相手と同じになる（[container.reqmts]）。
    # 結んでおかないと、代入したのに要素数が別々の未知になり、`size dst ≡
    # size src` に偽の反例が出る。`push_back など` の無効化の項目より先に置く。
    _entry(
        rf"^_ZN{_NS}\d*(?:vector|basic_string|deque|list|forward_list"
        rf"|map|set|multimap|multiset|flat_map|flat_set|flat_multimap|flat_multiset|unordered_map|unordered_set|unordered_multimap|unordered_multiset)I.*EaS{_TAG}E[RO]",
        "コンテナの代入",
        [("invalidates", "this"), ("copies", "size")],
        "相手と同じ要素数になる。取り出してあった参照やイテレータは無効になる",
    ),
    # swap は入れ替えるだけなので、どちらも分からなくなることはない。契約が
    # 無いと、`a.swap(b)` のあとに `*a` が使えるかどうかさえ言えなくなる。
    _entry(
        rf"^_ZN{_NS}\d*(?:optional|unique_ptr)I.*E4swap{_TAG}ER"
        rf"|^_ZN{_NS}4swap{_TAG}.*(?:optional|unique_ptr)I",
        "std::optional::swap",
        [
            ("invalidates", "this"),
            ("swaps", "engaged"),
            ("swaps", HELD_CLAUSE),
        ],
        "相手と中身を入れ替える",
    ),
    _entry(
        r"^_ZNSt(?:\d+__[a-z0-9]+)?\d*optionalI.*E7emplace",
        "std::optional::emplace",
        [("sets", "engaged")],
        "",
    ),
    # value_or は、値を持っていればそれを、持っていなければ渡した方を返す
    # （[optional.observe]）。`value` の項目より先に照合する必要がある。
    _entry(
        rf"^_ZN{_CV}{_NS}\d*optionalI.*E8value_or",
        "std::optional::value_or",
        [
            ("ensures", "engaged this → (result ≡ held this)"),
            ("ensures", "¬ engaged this → (result ≡ *arg1)"),
        ],
        "値を持っていればその値を、持っていなければ渡した方を返す",
    ),
    _entry(
        rf"^_ZN{_CV}{_NS}\d*(?:optional|expected|__optional_storage_base)I.*E5value",
        "std::optional::value",
        [("throws", "¬ engaged this")],
        "値を持たないときは std::bad_optional_access を投げる",
    ),
    # expected::error は、エラーを持っていないときに呼ぶと未定義動作である
    # （[expected.object.obs]/12）。value() が投げるのとは扱いが違う。
    _entry(
        rf"^_ZN{_CV}{_NS}\d*expectedI.*E5error",
        "std::expected::error",
        [("requires", "¬ engaged this")],
        "値を持っているときに呼ぶと未定義動作（例外は投げない）",
    ),
    # --- イテレータどうしの比較 ----------------------------------------------
    # 同じ列の終端イテレータは互いに等しい（[iterator.requirements.general]）。
    # これだけ言っておけば、`it != m.end()` が真の枝では `it` が終端でないことが
    # 出る。「違えば終端でない」と言うと嘘になる（終端でない 2 点も違うため）
    # ので、この向きでしか言わない。
    _entry(
        rf"^_ZN{_NS}eq{_TAG}.*(?:__tree|__map|__hash_map|__wrap|__list|__forward_list)_",
        "イテレータの operator==",
        [
            ("ensures", "(past_end arg0 × past_end arg1) → result"),
            ("ensures", "result → (past_end arg0 ≡ past_end arg1)"),
        ],
        "同じ列の終端イテレータどうしは等しく、等しいなら終端かどうかも一致する",
    ),
    _entry(
        rf"^_ZN{_NS}ne{_TAG}.*(?:__tree|__map|__hash_map|__wrap|__list|__forward_list)_",
        "イテレータの operator!=",
        [
            ("ensures", "(past_end arg0 × past_end arg1) → ¬ result"),
            ("ensures", "¬ result → (past_end arg0 ≡ past_end arg1)"),
            # 終端と違うなら、終端ではない。`for (it = begin; it != end; ++it)`
            # の見張りが `¬ past_end it` を立てるのに要る。これが無いと、
            # `++` の側で「終端でない」と断じるほかなくなる。
            ("ensures", "(result × past_end arg1) → ¬ past_end arg0"),
            ("ensures", "(result × past_end arg0) → ¬ past_end arg1"),
        ],
        "同じ列の終端イテレータどうしは等しいので、違えばどちらかは終端でない",
    ),
    # 探す側のアルゴリズムは、見つからなければ末尾のイテレータを返す
    # ([alg.find] ほか)。見つかったかどうかはここでは言えないので、終端かどうかを
    # 未知にしておく。守らずに参照外しすれば捕まり、`it != v.end()` で守れば通る。
    # `min_element` / `max_element` は、終端を返すのが「範囲が空のとき」であって
    # 探索の失敗ではないため、ここには入れない。
    _entry(
        rf"^_ZN{_NS}\d*"
        + _names(
            "find",
            "find_if",
            "find_if_not",
            "adjacent_find",
            "search_n",
            "lower_bound",
            "upper_bound",
            "partition_point",
        )
        + rf"{_TAG}I",
        "std::find など（探す側のアルゴリズム）",
        [("sets_result_unknown", "past_end"), ("same_range", "true")],
        "見つからなければ末尾のイテレータを返す。参照外しの前に末尾と比べること",
    ),
    # 探す側のうち、対を 2 つ取るもの。どちらの対も同じ列から来ていること。
    # The searching algorithms that take two pairs: each pair from one sequence.
    _entry(
        rf"^_ZN{_NS}\d*"
        + _names("find_first_of", "search", "find_end")
        + rf"{_TAG}I",
        "std::search など（探す側で対を 2 つ取るもの）",
        [
            ("sets_result_unknown", "past_end"),
            ("same_range", "arg0 arg1"),
            ("same_range", "arg2 arg3"),
        ],
        "見つからなければ末尾のイテレータを返す。どちらの対も同じ列から取ったもので"
        "あること",
    ),
    # --- イテレータの対を取るアルゴリズム ------------------------------------
    # `[first, last)` は範囲でなければならない（[algorithms.requirements]/1）。
    # 別々の列から取った対や、先頭と末尾を逆に渡した形は範囲にならない。
    # 列を書き換えるもの。読むだけのものと分ける。どの添字がどう変わるかは
    # 追えないので、要素の値は捨てる側に倒す（`cirproof/symexec.py` の
    # `_WRITES_ELEMENT_VALUES`）。並べ替えは、値の集まりは同じでも添字ごとの
    # 値が変わるので、ここに入れる。
    _entry(
        rf"^_ZN{_NS}\d*(?:4sort|7reverse|4fill|6copy_n|11stable_sort"
        rf"|6unique|6rotate|7shuffle|7replace){_TAG}I",
        "std::sort など（列を書き換える）",
        [("same_range", "true"), ("writes_elements", "true")],
        "`[first, last)` が同じ列の正しい並びでなければ未定義動作",
    ),
    _entry(
        rf"^_ZN{_NS}\d*(?:5count|8for_each|6all_of|6any_of|7none_of"
        rf"|11min_element|11max_element|10accumulate|5equal){_TAG}I",
        "std::sort など（イテレータの対）",
        [("same_range", "true")],
        "`[first, last)` は、同じ列から取った、その並びのイテレータでなければ"
        "ならない",
    ),
    # --- 文字列から数へ ------------------------------------------------------
    # `clamp` は `hi < lo` のとき動作が未定義である（[alg.clamp]/2）。順序を
    # 取り違えた呼び出しがそのまま通ってしまうので、事前条件として置く。
    # `clamp` is undefined when `hi < lo` ([alg.clamp]/2): without this, the
    # arguments swapped by mistake go through.
    _entry(
        rf"^_ZN{_NS}\d*{_names('clamp')}{_TAG}I",
        "std::clamp",
        [("requires", "¬ (*arg2 < *arg1)")],
        "下限より小さい上限を渡すと動作は未定義（[alg.clamp]/2）",
    ),
    # `nth_element` は `[first, nth)` と `[nth, last)` がどちらも範囲である
    # ことが前提（[alg.nth.element]/1）。ここでは対が同じ列から来ていることを
    # 見る。`nth` が範囲の外にあるかどうかは、イテレータの値を追えないので
    # 見ていない。
    # Both halves must be ranges; here the pair is checked to come from the same
    # sequence. Whether `nth` lies outside is not checked: the iterator's value
    # is not followed.
    _entry(
        rf"^_ZN{_NS}\d*{_names('nth_element')}{_TAG}I",
        "std::nth_element",
        [("same_range", "true")],
        "`[first, nth)` と `[nth, last)` がどちらも範囲であること",
    ),
    # 範囲の対を取るだけのもの。別々の列から取った対を捕まえる。
    # Algorithms that only take a range pair; a pair from two sequences is
    # caught.
    _entry(
        rf"^_ZN{_NS}\d*"
        + _names(
            "__count_if",
            "count_if",
            "count",
            "iota",
            "partial_sum",
            "adjacent_difference",
            "binary_search",
            "is_sorted",
            "is_sorted_until",
            "equal_range",
            "equal",
            "mismatch",
        )
        + rf"{_TAG}I",
        "std::count_if / iota / partial_sum など",
        [("same_range", "true")],
        "`[first, last)` が範囲であること（[algorithms.requirements]/1）。"
        "`iter_swap` は別々の列の要素を交換してよいので、ここには入れない",
    ),
    # `iter_swap` は 2 つの要素を交換する（[alg.swap]）。別々の列の要素を
    # 交換してよいので「対が同じ列から」は課さない。どちらも参照外しできる
    # 場所でなければならないことだけを言う。
    _entry(
        rf"^_ZN{_NS}\d*" + _names("iter_swap") + rf"{_TAG}I",
        "std::iter_swap",
        [("writes_elements", "true")],
        "2 つの要素を交換する。別々の列の要素でもよい",
    ),
    # 対を 2 つ取るアルゴリズム（[alg.set.operations] ほか）。どちらの対も
    # 同じ列から来ていなければならない。1 つめだけ見ていたころは、
    # `includes(a.begin(), a.end(), b.begin(), c.end())` が素通りしていた。
    # Algorithms taking two pairs: both must come from one sequence each.
    _entry(
        rf"^_ZN{_NS}\d*"
        + _names(
            "includes",
            "lexicographical_compare",
            "set_union",
            "set_intersection",
            "set_difference",
            "set_symmetric_difference",
            "merge",
        )
        + rf"{_TAG}I",
        "std::includes / set_union など（対を 2 つ取るもの）",
        [("same_range", "arg0 arg1"), ("same_range", "arg2 arg3")],
        "どちらの対も、同じ列から取ったものであること",
    ),
    # stoi などは、数として読めなければ std::invalid_argument を、表せる範囲を
    # 越えれば std::out_of_range を投げる（[string.conversions]）。投げるかどうか
    # は文字列の中身で決まり、それをここで表す手段はない。投げうることだけを
    # 言っておけば、投げないと宣言した関数の中での呼び出しは捕まる。
    _entry(
        rf"^_ZN{_NS}\d*(?:4sto[ilfd]|5sto(?:ul|ll|ld)|6stoull)",
        "std::stoi など",
        [("throws", "true")],
        "数として読めなければ std::invalid_argument、範囲を越えれば "
        "std::out_of_range を投げる",
    ),
    # --- std::any ------------------------------------------------------------
    # 値を返す形は、格納している型が違えば std::bad_any_cast を投げる。
    # ポインタを返す形は投げずに null を返す（[any.nonmembers]）。
    _entry(
        rf"^_ZN{_NS}\d*8any_cast{_TAG}I(?!.*__add_pointer).*3anyE",
        "std::any_cast (値)",
        [("throws", "true")],
        "格納している型が違えば std::bad_any_cast を投げる",
    ),
    _entry(
        rf"^_ZN{_NS}\d*8any_cast{_TAG}I.*__add_pointer",
        "std::any_cast (ポインタ)",
        [("may_return_null", "result")],
        "格納している型が違えば null を返す（例外は投げない）",
    ),
    # --- 連続した列の添字アクセス -------------------------------------------
    # operator[] は範囲外のとき未定義動作。at() は例外を投げるので対象外。
    _entry(
        rf"^_ZN{_CV}{_NS}\d*(?:vector|array|span|basic_string|basic_string_view|deque|list|forward_list|map|set|multimap|multiset|flat_map|flat_set|flat_multimap|flat_multiset|unordered_map|unordered_set|unordered_multimap|unordered_multiset)I.*E(?:4size|6length)",
        "std::vector::size",
        [("counts", "size")],
        "要素数を返す",
    ),
    # capacity は、確保済みの大きさを返す。要素数以上であることが規格で定まって
    # いる（[vector.capacity]）ので、そこまで言っておく。これがないと
    # `v.reserve(n); v.capacity()` のような形で何も分からない。
    _entry(
        rf"^_ZN{_CV}{_NS}\d*(?:vector|basic_string)I.*E8capacity",
        "std::vector::capacity",
        [("counts", "capacity"), ("ensures", "size this ≤ capacity this")],
        "確保済みの大きさを返す。要素数以上である",
    ),
    # 既定構築した string_view / span は空である（[string.view.cons]）。要素数が
    # 分からないままだと、`sv[0]` のような形で何も言えない。
    _entry(
        r"^_ZNSt(?:\d+__[a-z0-9]+)?\d*(?:basic_string_view|span)I.*C[12]"
        r"(?:B\d+[A-Za-z0-9_]*)?(?:I.*)?Ev$",
        "std::string_view の既定構築",
        [("resizes", "0")],
        "既定構築では空になる",
    ),
    _entry(
        rf"^_ZN{_CV}{_NS}\d*(?:vector|array|span|basic_string_view)I.*Eix",
        "std::vector::operator[]",
        [
            ("requires", "arg1 < size this"),
            ("derives", "this"),
            # 返した参照の指す先を、その添字の要素の値と結ぶ。結ばないと、
            # 要素を読んでも値が分からないままになる。
            ("ensures", "*result ≡ elem this arg1"),
        ],
        "範囲外の添字は未定義動作。返した参照は、列が変更されると無効になる",
    ),
    _entry(
        rf"^_ZN{_CV}{_NS}\d*basic_stringI.*Eix",
        "std::basic_string::operator[]",
        [
            ("requires", "arg1 ≤ size this"),
            ("derives", "this"),
            # 範囲の中なら、その添字の文字。`pos == size()` のときは終端の
            # NUL を指す（[string.access]/2）ので、場合を分けて書く。
            ("ensures", "arg1 < size this → *result ≡ elem this arg1"),
            ("ensures", "arg1 ≡ size this → *result ≡ 0"),
        ],
        "pos == size() のときは charT() への参照を返す。それを越えると未定義動作",
    ),
    # `front` と `back` は添字が決まっているので、要素の値とも結べる。ひとつの
    # 項目にまとめていると、どちらの添字かを書けない。
    _entry(
        rf"^_ZN{_CV}{_NS}\d*(?:vector|array|basic_string|basic_string_view|span|deque|list|forward_list)I.*E5front",
        "std::vector::front",
        [
            ("requires", "0 < size this"),
            ("derives", "this"),
            ("ensures", "*result ≡ elem this 0"),
        ],
        "空の列に対しては未定義動作。返した参照は、列が変更されると無効になる",
    ),
    _entry(
        rf"^_ZN{_CV}{_NS}\d*(?:vector|array|basic_string|basic_string_view|span|deque|list)I.*E4back",
        "std::vector::back",
        [
            ("requires", "0 < size this"),
            ("derives", "this"),
            ("ensures", "*result ≡ elem this (size this - 1)"),
        ],
        "空の列に対しては未定義動作。返した参照は、列が変更されると無効になる",
    ),
    _entry(
        r"^_ZNSt(?:\d+__[a-z0-9]+)?\d*(?:vector|basic_string|deque|list)I.*E8pop_back",
        "std::vector::pop_back",
        [
            ("requires", "0 < size this"),
            ("invalidates", "this"),
            ("resizes", "size this - 1"),
        ],
        "空の列に対しては未定義動作",
    ),
    # コンテナアダプタ（stack / queue / priority_queue）。空のときに
    # top / front / back / pop を呼ぶと未定義動作である
    # （[stack.defn] / [queue.defn] / [priqueue.members] の Preconditions）。
    # 中身のコンテナとは別の型なので、綴りを分けて書く必要がある。
    _entry(
        rf"^_ZN{_CV}{_NS}\d*(?:stack|priority_queue)I.*E3top",
        "std::stack::top / std::priority_queue::top",
        [("requires", "0 < size this")],
        "空のときは未定義動作。返した参照は、積み降ろしで無効になる",
    ),
    _entry(
        rf"^_ZN{_CV}{_NS}\d*5queueI.*E5front",
        "std::queue::front",
        [("requires", "0 < size this")],
        "空のときは未定義動作",
    ),
    _entry(
        rf"^_ZN{_CV}{_NS}\d*5queueI.*E4back",
        "std::queue::back",
        [("requires", "0 < size this")],
        "空のときは未定義動作",
    ),
    _entry(
        rf"^_ZN{_NS}\d*(?:stack|queue|priority_queue)I.*E3pop",
        "std::stack::pop など",
        [
            ("requires", "0 < size this"),
            ("invalidates", "this"),
            ("resizes", "size this - 1"),
        ],
        "空のときは未定義動作。降ろすと 1 つ減る",
    ),
    _entry(
        rf"^_ZN{_NS}\d*(?:stack|queue|priority_queue)I.*E(?:4push|7emplace)",
        "std::stack::push など",
        [("invalidates", "this"), ("resizes", "size this + 1")],
        "積むと 1 つ増える",
    ),
    _entry(
        rf"^_ZN{_CV}{_NS}\d*(?:stack|queue|priority_queue)I.*E4size",
        "std::stack::size など",
        [("counts", "size")],
        "積んである数を返す",
    ),
    _entry(
        rf"^_ZN{_CV}{_NS}\d*(?:stack|queue|priority_queue)I.*E5empty",
        "std::stack::empty など",
        [("returns_pred", "size this ≡ 0")],
        "空かどうかを返す",
    ),
    _entry(
        r"^_ZNSt(?:\d+__[a-z0-9]+)?\d*(?:deque|list|forward_list)I.*E(?:9pop_front)",
        "std::deque::pop_front",
        [
            ("requires", "0 < size this"),
            ("invalidates", "this"),
            ("resizes", "size this - 1"),
        ],
        "空の列に対しては未定義動作",
    ),
    # --- 要素数の増減が分かっている操作 ------------------------------------
    # 要素数を忘れてしまうと、`push_back` のあとに `v[0]` を読む形が証明でき
    # なくなる。規格が増減を定めているものは、その増減を契約として持つ。
    # 文字列の `push_back` は文字を値で取る。コンテナのほうは要素を参照で
    # 取るので、`*arg1` と書くと文字列で「`*` を書けるのはポインタに対してだけ」
    # になり、その関数ごと検証できなくなる（実際に作り込んだ）。先に置く。
    _entry(
        rf"^_ZN{_NS}\d*basic_stringI.*E9push_back",
        "std::string::push_back",
        [
            ("invalidates", "this"),
            ("resizes", "size this + 1"),
            ("ensures", "0 < size this"),
            ("ensures", "elem this (size this - 1) ≡ arg1"),
        ],
        "末尾に文字が1つ増える。取り出してあった参照やイテレータは無効になる",
    ),
    # 末尾に足すものと先頭に足すものを分ける。まとめたまま「末尾が渡した値」と
    # 書くと、`push_front` で嘘になる（実際に作り込んだ）。
    _entry(
        rf"^_ZN{_NS}\d*(?:vector|basic_string|deque|list|forward_list)I.*E"
        r"(?:9push_back|12emplace_back)",
        "std::vector::push_back / emplace_back",
        [
            ("invalidates", "this"),
            ("resizes", "size this + 1"),
            # 増えたあとは空でない。`size this + 1` だけだと、要素数の型の上限で
            # 一周して 0 に戻る経路が残り、「空かもしれない」と言われてしまう。
            # 規格は要素数が `max_size()` を越えないことを定めている
            # （[vector.capacity]）ので、一周は起こらない。
            ("ensures", "0 < size this"),
            # 足した要素の値。中身を変えうる呼び出しでは要素の値をいったん
            # 捨てるので、そのあとにこの等式が積まれる。ほかの添字は未知の
            # ままで、足したところだけが分かる。
            ("ensures", "elem this (size this - 1) ≡ *arg1"),
        ],
        "要素が1つ増える。取り出してあった参照やイテレータは無効になる",
    ),
    _entry(
        rf"^_ZN{_NS}\d*(?:deque|list|forward_list)I.*E"
        r"(?:10push_front|13emplace_front)",
        "std::deque::push_front / emplace_front",
        [
            ("invalidates", "this"),
            ("resizes", "size this + 1"),
            ("ensures", "0 < size this"),
            # 先頭に足すので、入るのは 0 番目である。ほかの要素は添字が 1 つ
            # ずつずれるが、要素の値はいったん捨てるので矛盾しない。
            ("ensures", "elem this 0 ≡ *arg1"),
        ],
        "先頭に要素が1つ増える。取り出してあった参照やイテレータは無効になる",
    ),
    _entry(
        rf"^_ZN{_NS}\d*(?:vector|basic_string|deque|list|forward_list"
        r"|map|set|multimap|multiset|flat_map|flat_set|flat_multimap|flat_multiset|unordered_map|unordered_set|unordered_multimap|unordered_multiset)I.*E5clear",
        "std::vector::clear",
        [("invalidates", "this"), ("resizes", "0")],
        "要素数が 0 になる。取り出してあった参照やイテレータは無効になる",
    ),
    _entry(
        rf"^_ZN{_NS}\d*(?:vector|basic_string|deque)I.*E"
        r"(?:7reserve|13shrink_to_fit)",
        "std::vector::reserve / shrink_to_fit",
        [("invalidates", "this"), ("resizes", "size this")],
        "容量だけが変わる。要素数は変わらないが、参照やイテレータは無効になる",
    ),
    # 終端のイテレータは、要素を指していない。参照外しは未定義動作
    # （[iterator.requirements.general]/8）。どこを指しているかを追うかわりに、
    # 「終端から取った」という旗を立てて、参照外しのところで見る。
    # The end iterator points at no element, and dereferencing it is undefined
    # ([iterator.requirements.general]/8). Rather than track the position, mark
    # what came from the end and look at the mark where it is dereferenced.
    _entry(
        rf"^_ZN{_CV}{_NS}\d*(?:vector|array|basic_string|basic_string_view|span|deque"
        r"|map|set|multimap|multiset|flat_map|flat_set|flat_multimap|flat_multiset|unordered_map|unordered_set|unordered_multimap|unordered_multiset|list|forward_list)I.*E(?:3end|4cend|4rend|5crend)",
        "std::vector::end",
        [("derives", "this"), ("sets_result", "past_end")],
        "終端のイテレータは要素を指していない。参照外しは未定義動作",
    ),
    # 空の列では `begin()` と `end()` が同じものになるので、返したイテレータは
    # 終端である。`empty()` や `size()` で守れば参照外しが通る。
    _entry(
        rf"^_ZN{_CV}{_NS}\d*(?:vector|array|basic_string|basic_string_view"
        r"|span|deque|list|forward_list)I.*E(?:5begin|6cbegin|6rbegin|7crbegin)",
        "std::vector::begin",
        [("sets_result_pred", "past_end ≡ (size this ≡ 0)"), ("derives", "this")],
        "空の列では終端と同じものを返す。返したイテレータは、列が変更されると"
        "無効になる",
    ),
    _entry(
        rf"^_ZN{_CV}{_NS}\d*(?:vector|array|basic_string|basic_string_view"
        r"|span|deque)I.*E(?:4data|5c_str)",
        "std::vector::data / c_str",
        [("derives", "this")],
        "返した参照は、列が変更されると無効になる",
    ),
    _entry(
        # イテレータの参照外し。libc++ は `__wrap_iter`、libstdc++ は
        # `__normal_iterator` でラップする。どちらも中身は生ポインタだが、
        # 演算子を通るので、契約が無いと参照外しが検査の網から外れる。
        # `de` が operator*、`pt` が operator->、`ix` が operator[]。
        rf"^_ZNK?(?:{_NS}|9__gnu_cxx)\d*(?:__wrap_iter|__normal_iterator"
        rf"|__map_iterator|__map_const_iterator|__tree_iterator|__tree_const_iterator"
        rf"|__hash_map_iterator|__hash_map_const_iterator"
        rf"|__list_iterator|__list_const_iterator"
        rf"|__forward_list_iterator|__forward_list_const_iterator"
        rf"|_Rb_tree_iterator|_Rb_tree_const_iterator)I.*E"
        rf"(?:de|pt|ix){_TAG}[Ev]",
        "イテレータの参照外し (operator* / operator-> / operator[])",
        [("requires", "¬ past_end this"), ("derives", "this")],
        "取り出し元の列が変更されていれば、そのイテレータは無効になっている。"
        "終端のイテレータは要素を指していないので参照外しできない",
    ),
    _entry(
        # イテレータを動かす演算。動かした先は終端とは限らないので、旗を下ろす。
        # `pp` が operator++、`mm` が operator--、`pL` / `mI` が += / -=。
        # Moving an iterator: where it lands need not be the end, so the mark
        # comes off.
        rf"^_ZN{_NS}\d*(?:__wrap_iter|__normal_iterator"
        rf"|__list_iterator|__list_const_iterator"
        rf"|__forward_list_iterator|__forward_list_const_iterator"rf")I.*E(?:pp|mm|pL|mI){_TAG}",
        "イテレータを動かす (operator++ / operator-- / += / -=)",
        # 動かした先が終端かどうかは分からない。最後の要素から進めれば終端に
        # なる。`clears past_end`（終端ではない）と書いていたため、
        # `auto it = v.begin(); ++it; *it;` が要素 1 つの列でも通っていた。
        # 見張りの `it != end` のほうで「終端でない」が立つようにしたので、
        # ここは忘れるだけでよい。
        [("forgets", "past_end")],
        "動かした先は終端とは限らない",
    ),
    _entry(
        # イテレータの代入とコピー構築。入れ替え先がもとの由来を引き継ぐ。
        # `aS` が operator=、`C1` / `C2` がコンストラクタ。
        rf"^_ZN{_NS}\d*(?:__wrap_iter|__normal_iterator)I.*E(?:aS|C[12]){_TAG}E",
        "イテレータの代入・コピー構築",
        [("rederives", "arg1")],
        "入れ替え先のイテレータは、入れ替え元と同じ列の同じ世代から取り出したものになる",
    ),
    # resize は要素数をそのまま置き換える（[vector.capacity]）。要素数が分かれば、
    # そのあとの添字が範囲内であることを証明できる。
    _entry(
        rf"^_ZN{_NS}\d*(?:vector|basic_string|deque)I.*E6resize{_TAG}E[mj]$",
        "std::vector::resize",
        [("resizes", "arg1"), ("invalidates", "this")],
        "要素数を引数のとおりにする",
    ),
    _entry(
        # basic_string は [string.require]/4.2 で、列挙された 9 個
        # （operator[] / at / data / front / back / begin / rbegin / end / rend）
        # 以外のすべての非 const メンバ関数が無効化すると定めている。vector が
        # 操作を列挙する形（[container.reqmts]/67）とは逆向きの規定なので、
        # append や operator+= も無効化に含める。
        rf"^_ZN{_NS}\d*(?:vector|basic_string|deque|map|set|multimap|multiset|flat_map|flat_set|flat_multimap|flat_multiset|unordered_map|unordered_set|unordered_multimap|unordered_multiset)I.*E"
        r"(?:9push_back|12emplace_back|10push_front|13emplace_front|6insert|5erase|5clear"
        r"|6resize|7reserve|6assign|6append|7replace|13shrink_to_fit|4swap|8pop_back"
        r"|9pop_front|20resize_and_overwrite|6rehash|pL|aS)",
        "std::vector::push_back など",
        [("invalidates", "this")],
        "列を変更するので、取り出してあった参照やイテレータが無効になる",
    ),
    _entry(
        rf"^_ZN{_CV}{_NS}\d*(?:vector|array|span|basic_string|basic_string_view|deque"
        rf"|list|forward_list|map|set|multimap|multiset|flat_map|flat_set|flat_multimap|flat_multiset|unordered_map|unordered_set|unordered_multimap|unordered_multiset)I.*E5empty",
        "std::vector::empty",
        [("returns_pred", "size this ≡ 0")],
        "要素数が 0 かどうかを返す",
    ),
    _entry(
        rf"^_ZN{_CV}{_NS}\d*(?:vector|array|basic_string)I.*E2at",
        "std::vector::at",
        [
            ("throws", "¬ (arg1 < size this)"),
            ("derives", "this"),
            # 投げずに返ったなら、その添字の要素の値を指す参照である。
            ("ensures", "*result ≡ elem this arg1"),
        ],
        "範囲外のときは std::out_of_range を投げる",
    ),
    # --- 列の一部を切り出す -------------------------------------------------
    # `substr` は pos > size() のときに投げる。pos == size() は空の列を返すので
    # よい（[string.view.ops]、[string.substr]）。
    _entry(
        rf"^_ZN{_CV}{_NS}\d*(?:basic_string|basic_string_view)I.*E6substr",
        "std::basic_string_view::substr",
        [("throws", "size this < arg1")],
        "pos が size() を越えるときは std::out_of_range を投げる。"
        "返るのは元の列と同じ中身を指す別の view なので、`derives` は付けない",
    ),
    # `remove_prefix` / `remove_suffix` は n ≤ size() が事前条件であり、
    # 越えれば未定義動作（[string.view.modifiers]）。
    _entry(
        r"^_ZNSt(?:\d+__[a-z0-9]+)?\d*basic_string_viewI.*E13remove_prefix",
        "std::basic_string_view::remove_prefix",
        [
            ("requires", "arg1 ≤ size this"),
            ("resizes", "size this - arg1"),
            ("invalidates", "this"),
        ],
        "n が size() を越えると未定義動作。先頭から n 文字を外す",
    ),
    _entry(
        r"^_ZNSt(?:\d+__[a-z0-9]+)?\d*basic_string_viewI.*E13remove_suffix",
        "std::basic_string_view::remove_suffix",
        [
            ("requires", "arg1 ≤ size this"),
            ("resizes", "size this - arg1"),
            ("invalidates", "this"),
        ],
        "n が size() を越えると未定義動作。末尾から n 文字を外す",
    ),
    # --- variant ------------------------------------------------------------
    # どの選択肢が活性かを番号で持つ。`std::get<T>` は、その型が活性でなければ
    # `std::bad_variant_access` を投げる（[variant.get]）。番号は実体ごとに
    # 変わるので、マングル名から読む。
    _entry(
        rf"^_ZNK?{_NS}\d*7variantI.*E5index",
        "std::variant::index",
        [("counts", "index")],
        "いま活性な選択肢の番号を返す",
    ),
    _entry(
        rf"^_ZN{_NS}\d*17holds_alternative",
        "std::holds_alternative",
        [("returns_pred", "index arg0 ≡ {index}")],
        "その型が活性かどうかを返す",
        fill=_alternative_index,
    ),
    # 組を 2 つの値から作る構築。マングル名の末尾が参照 2 つになるので、
    # コピー構築（参照 1 つ）と見分けられる。結ばないと、作ったばかりの組の
    # 要素が未知のままになる。
    _entry(
        rf"^_ZN{_NS}\d*4pairI.*C[12]{_TAG}.*(?:OS\d+_OS\d+_|RKT_RKT0_)$",
        "std::pair の構築（2 つの値から）",
        [
            ("ensures", "arg0.first ≡ *arg1"),
            ("ensures", "arg0.second ≡ *arg2"),
        ],
        "渡した 2 つの値をそのまま持つ",
    ),
    # 組のコピー構築。構造化束縛は、組を一時オブジェクトへ写してから `get` を
    # 呼ぶので、ここを結ばないと要素が元の組と切れる。構築なので、代入と違って
    # 古い状態と矛盾する心配がなく、等式で結んでよい。
    _entry(
        rf"^_ZN{_NS}\d*4pairI.*C[12]{_TAG}.*ERN",
        "std::pair のコピー構築",
        [
            ("ensures", "arg0.first ≡ arg1.first"),
            ("ensures", "arg0.second ≡ arg1.second"),
        ],
        "要素をそのまま写す",
    ),
    # 組の要素を取り出す。構造化束縛 (`auto [a, b] = p;`) はこれを通る。
    # 結ばないと、取り出した値が呼び出し側で元のメンバと切れる。
    _entry(
        rf"^_ZN{_NS}\d*(?:3get|10__get_pairILm\d+EE3get){_TAG}.*4pairI",
        "std::get (pair)",
        [("ensures", "*result ≡ arg0.{member}")],
        "組の要素への参照を返す",
        fill=_pair_member,
    ),
    _entry(
        rf"^_ZN{_NS}\d*3get{_TAG}I.*7variantI",
        "std::get (variant)",
        [("throws", "index arg0 ≢ {index}")],
        "その型が活性でなければ std::bad_variant_access を投げる",
        fill=_alternative_index,
    ),
    # span の切り出しは、いずれも範囲に収まっていることが事前条件である
    # （[span.sub]）。越えれば未定義動作で、例外にはならない。
    _entry(
        rf"^_ZN{_CV}{_NS}\d*spanI.*E7subspan",
        "std::span::subspan",
        [("requires", "arg1 ≤ size this")],
        "offset が size() を越えると未定義動作（例外は投げない）",
    ),
    _entry(
        rf"^_ZN{_CV}{_NS}\d*spanI.*E(?:5first|4last)",
        "std::span::first / last",
        [("requires", "arg1 ≤ size this")],
        "count が size() を越えると未定義動作（例外は投げない）",
    ),
    # --- 標準ライブラリの破棄（受け皿） ---------------------------------------
    # ここまでで当たらなかった破棄。契約が無いと「何をするか分からない関数」と
    # して扱われ、局所のオブジェクトを 1 つ作っただけで、呼び出し側が引数に
    # ついて知っていたことまで消える。破棄が触るのは自分の持ち物だけなので、
    # それだけを言う。
    #
    # 資源を手放す破棄（`lock_guard`、`unique_ptr`、`thread` など）は、この項目
    # より前に自分の契約を持っている。先に当たったほうが使われるので、ここに
    # 落ちてくるのは「持ち物を手放すだけ」のものだけである。
    _entry(
        rf"^_ZN{_CV}{_NS}.*D[0-2]{_TAG}Ev$",
        "標準ライブラリのオブジェクトの破棄",
        [("invalidates", "this")],
        "自分の持ち物を手放す。取り出してあった参照やイテレータは無効になる",
    ),
]


def result_label(symbol: str) -> str | None:
    """その呼び出しの戻り値が指す記憶域の呼び名。"""
    entry = find(symbol)
    if entry is None or not entry.result_label:
        return None
    return entry.result_label


def unsupported_reason(symbol: str) -> str | None:
    """その呼び出しが、契約として扱えない理由。扱えるなら None。"""
    entry = find(symbol)
    if entry is None or not entry.unsupported:
        return None
    return f"`{entry.name}`: {entry.unsupported}"


def lookup(symbol: str) -> spec_mod.FunctionSpec | None:
    """マングル名から、標準ライブラリの契約を引く。"""
    entry = find(symbol)
    if entry is None:
        return None
    filled: dict[str, str] = {}
    if entry.fill is not None:
        found = entry.fill(symbol)
        if found is None:
            # 実体ごとの値が決まらない。契約を当てにできないので付けない。
            return None
        filled = found
    texts = []
    for kind, text in entry.clauses:
        for key, value in filled.items():
            text = text.replace("{" + key + "}", value)
        texts.append((kind, text))
    clauses = [
        spec_mod.Clause(
            kind=kind,
            expr=spec_mod.Parser(spec_mod.tokenize(text)).parse_expr(),
            source=text,
            origin="stdlib",
            qualifier=entry.qualifier,
        )
        for kind, text in texts
    ]
    return spec_mod.FunctionSpec(name=entry.name, params=[], return_type=None, clauses=clauses)


def find(symbol: str) -> StdEntry | None:
    for entry in ENTRIES:
        if entry.pattern.search(symbol):
            return entry
    return None


def describe(symbol: str) -> str:
    """報告に出す、その項目の説明。"""
    entry = find(symbol)
    if entry is None:
        return symbol
    if entry.note:
        return f"{entry.name}（{entry.note}）"
    return entry.name
