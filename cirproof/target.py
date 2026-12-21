"""定理証明器が前提として持つ「C++ 言語仕様」と「ターゲット環境」の知識。

ターゲット環境の情報は CIR モジュールの属性から読み取る。ClangIR は
`cir.int_type_width` / `cir.size_type_width` / `dlti.dl_spec` / `cir.triple` と
いった形で、そのコンパイル対象の ABI をモジュールに保持しているため、検証器は
これをそのまま環境の公理として採用できる。

言語仕様の側は、どの演算がどの条件で未定義動作になるかを C++ のバージョンごと
に保持する。左シフトのように、同じ CIR 演算でも言語バージョンによって未定義動
作の範囲が変わるものがあるため、両者を分けて持つ。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

STD_YEARS = {
    "c++98": 1998,
    "c++03": 1998,
    "c++11": 2011,
    "c++14": 2014,
    "c++17": 2017,
    "c++20": 2020,
    "c++2a": 2020,
    "c++23": 2023,
    "c++2b": 2023,
    "c++26": 2026,
    "c++2c": 2026,
    "c++29": 2029,
    "c++2d": 2029,
}


@dataclass
class TargetInfo:
    """コンパイル対象の環境。CIR モジュール属性から得る。"""

    triple: str = "unknown"
    int_width: int = 32
    size_width: int = 64
    endianness: str = "little"
    type_widths: dict[str, int] = field(default_factory=dict)
    pointer_width: int = 64

    @classmethod
    def from_module_attributes(cls, attributes: str) -> "TargetInfo":
        def attr_int(name: str, default: int) -> int:
            m = re.search(rf"{re.escape(name)}\s*=\s*(\d+)", attributes)
            return int(m.group(1)) if m else default

        triple = "unknown"
        m = re.search(r'cir\.triple\s*=\s*"([^"]*)"', attributes)
        if m:
            triple = m.group(1)

        endianness = "little"
        m = re.search(r'"dlti\.endianness"\s*=\s*"([^"]*)"', attributes)
        if m:
            endianness = m.group(1)

        # dl_spec から整数型のビット幅を拾う（i32 = dense<32> ... の形）。
        type_widths: dict[str, int] = {}
        for name, width in re.findall(r"\b(i\d+|f\d+|bf16)\s*=\s*dense<(\d+)>", attributes):
            type_widths[name] = int(width)

        pointer_width = 64
        m = re.search(r"!cir\.ptr<!cir\.void>\s*=\s*#cir\.ptr_spec<size\s*=\s*(\d+)", attributes)
        if m:
            pointer_width = int(m.group(1))

        return cls(
            triple=triple,
            int_width=attr_int("cir.int_type_width", 32),
            size_width=attr_int("cir.size_type_width", 64),
            endianness=endianness,
            type_widths=type_widths,
            pointer_width=pointer_width,
        )

    @property
    def long_width(self) -> int:
        """`long` の幅。データモデルは target triple から決める。

        `dl_spec` が持っているのは LLVM 型のアラインメントであって C++ の型の幅
        ではないので、そちらからは導出できない。Windows は LLP64 で `long` が
        32 ビット、ほかの 64 ビット環境は LP64 である。
        """
        triple = self.triple.lower()
        if "windows" in triple or "win32" in triple:
            return 32
        return self.pointer_width

    @property
    def char_is_signed(self) -> bool:
        """素の `char` が符号付きか。処理系定義で、ABI ごとに決まる。"""
        triple = self.triple.lower()
        if any(arch in triple for arch in ("aarch64", "arm")) and "apple" not in triple:
            # ARM の Linux ABI では char は符号なし。
            return False
        if "powerpc" in triple or "s390" in triple:
            return False
        return True

    def describe(self) -> list[str]:
        return [
            f"target triple      : {self.triple}",
            f"int の幅           : {self.int_width} bit",
            f"long の幅          : {self.long_width} bit",
            f"size_t の幅        : {self.size_width} bit",
            f"ポインタの幅       : {self.pointer_width} bit",
            f"char の符号        : {'符号付き' if self.char_is_signed else '符号なし'}",
            f"エンディアン       : {self.endianness}",
        ]


@dataclass
class LanguageModel:
    """検証に使う C++ 言語仕様の知識。"""

    std: str = "c++17"

    @property
    def year(self) -> int:
        return STD_YEARS.get(self.std.lower(), 2017)

    # --- 整数演算に関する規則 ---------------------------------------------

    @property
    def signed_overflow_is_ub(self) -> bool:
        """符号付き整数演算のオーバーフローは、どのバージョンでも未定義動作。"""
        return True

    @property
    def unsigned_wraps(self) -> bool:
        """符号なし整数は法 2^N で計算される（未定義動作ではない）。"""
        return True

    @property
    def left_shift_of_negative_is_ub(self) -> bool:
        """負値の左シフト。C++20 以降は定義された動作になった (P0907R4)。"""
        return self.year < 2020

    @property
    def left_shift_overflow_limit(self) -> str | None:
        """符号付き左シフトの結果が収まるべき範囲。

        C++11 までは結果の型そのもの、C++14 と C++17 は対応する符号なし型
        （CWG 1457 による変更）、C++20 以降は法 2^N で制限がない。
        """
        if self.year >= 2020:
            return None
        if self.year >= 2014:
            return "unsigned"
        return "signed"

    @property
    def left_shift_overflow_is_ub(self) -> bool:
        """符号付き左シフトで値が型に収まらない場合に未定義動作となるか。"""
        return self.left_shift_overflow_limit is not None

    @property
    def twos_complement_guaranteed(self) -> bool:
        """符号付き整数の表現。C++20 で2の補数が保証された (P0907R4)。"""
        return self.year >= 2020

    @property
    def uninitialized_read_is_ub(self) -> bool:
        """不定値の読み出し。C++26 ではエラー性動作に格下げされた (P2795R5)。"""
        return self.year < 2026

    def describe(self) -> list[str]:
        return [
            f"言語バージョン                 : {self.std} ({self.year})",
            f"符号付きオーバーフロー         : 未定義動作",
            f"符号なしオーバーフロー         : 法 2^N で定義された動作",
            "負値の左シフト                 : "
            + ("未定義動作" if self.left_shift_of_negative_is_ub else "定義された動作 (P0907R4)"),
            "符号付き左シフトの桁あふれ     : "
            + {
                None: "法 2^N で定義された動作 (P0907R4)",
                "unsigned": "対応する符号なし型に収まらなければ未定義動作 (CWG 1457)",
                "signed": "結果の型に収まらなければ未定義動作",
            }[self.left_shift_overflow_limit],
            "不定値の読み出し               : "
            + ("未定義動作" if self.uninitialized_read_is_ub else "エラー性動作 (P2795R5)"),
            "符号付き整数の表現             : "
            + ("処理系定義" if not self.twos_complement_guaranteed else "2の補数 (P0907R4)"),
        ]


@dataclass
class Environment:
    """ターゲット環境と言語仕様をまとめたもの。"""

    target: TargetInfo
    language: LanguageModel

    def constants(self) -> dict[str, int]:
        """仕様記述で使える定数。ターゲット環境から導出する。"""
        char_bit = 8
        int_w = self.target.int_width
        long_w = self.target.long_width
        llong_w = 64
        short_w = 16
        size_w = self.target.size_width

        def smax(bits: int) -> int:
            return (1 << (bits - 1)) - 1

        def smin(bits: int) -> int:
            return -(1 << (bits - 1))

        def umax(bits: int) -> int:
            return (1 << bits) - 1

        table = {
            "CHAR_BIT": char_bit,
            "CHAR_MIN": smin(char_bit) if self.target.char_is_signed else 0,
            "CHAR_MAX": smax(char_bit) if self.target.char_is_signed else umax(char_bit),
            "SCHAR_MIN": smin(char_bit),
            "SCHAR_MAX": smax(char_bit),
            "UCHAR_MAX": umax(char_bit),
            "SHRT_MIN": smin(short_w),
            "SHRT_MAX": smax(short_w),
            "USHRT_MAX": umax(short_w),
            "INT_MIN": smin(int_w),
            "INT_MAX": smax(int_w),
            "UINT_MAX": umax(int_w),
            "LONG_MIN": smin(long_w),
            "LONG_MAX": smax(long_w),
            "ULONG_MAX": umax(long_w),
            "LLONG_MIN": smin(llong_w),
            "LLONG_MAX": smax(llong_w),
            "ULLONG_MAX": umax(llong_w),
            "SIZE_MAX": umax(size_w),
            "PTRDIFF_MIN": smin(size_w),
            "PTRDIFF_MAX": smax(size_w),
        }

        # AnTT や Haskell の流儀に合わせた綴りでも引けるようにする。
        camel = {
            "CHAR_BIT": "charBit",
            "CHAR_MIN": "charMin",
            "CHAR_MAX": "charMax",
            "SCHAR_MIN": "scharMin",
            "SCHAR_MAX": "scharMax",
            "UCHAR_MAX": "ucharMax",
            "SHRT_MIN": "shortMin",
            "SHRT_MAX": "shortMax",
            "USHRT_MAX": "ushortMax",
            "INT_MIN": "intMin",
            "INT_MAX": "intMax",
            "UINT_MAX": "uintMax",
            "LONG_MIN": "longMin",
            "LONG_MAX": "longMax",
            "ULONG_MAX": "ulongMax",
            "LLONG_MIN": "llongMin",
            "LLONG_MAX": "llongMax",
            "ULLONG_MAX": "ullongMax",
            "SIZE_MAX": "sizeMax",
            "PTRDIFF_MIN": "ptrdiffMin",
            "PTRDIFF_MAX": "ptrdiffMax",
        }
        for upper, lower in camel.items():
            table[lower] = table[upper]
        return table

    def describe(self) -> list[str]:
        return self.target.describe() + self.language.describe()
