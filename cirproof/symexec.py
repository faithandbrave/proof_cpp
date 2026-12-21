"""CIR の記号実行と検証条件 (VC) の生成。

CIR は構造化制御フローを保持しているため、基本ブロックの集合ではなく入れ子に
なった演算の木として実行できる。ここでは関数本体をパスごとに記号実行し、

* 未定義動作が起きない条件（言語仕様に由来する）
* 事後条件

の2種類の検証条件を Z3 の論理式として組み立てる。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

import z3

from . import spec as spec_mod
from .cirtypes import (
    ArrayType,
    BoolType,
    FloatType,
    IntType,
    OpaqueType,
    PtrType,
    Type,
    VoidType,
    parse_type,
)
from .parse import Func, Module, Op
from .target import Environment


class UnsupportedConstruct(Exception):
    """検証器がまだ意味を与えていない構文に出会った。"""


# --- 値と場所 --------------------------------------------------------------


@dataclass(frozen=True)
class Place:
    """ポインタ値。記憶域セルとその中のオフセットで表す。"""

    cell: int
    offset: z3.ExprRef  # BitVec(64)


@dataclass(frozen=True)
class Value:
    ty: Type
    expr: object  # BitVecRef / BoolRef / Place


@dataclass
class Cell:
    """1つの記憶域（`cir.alloca` または引数ポインタの指す先）。"""

    ident: int
    name: str
    elem_ty: Type
    count: int | None  # 要素数。None は大きさ不明（外部の記憶域）
    external: bool = False


IDX = z3.BitVecSort(64)

# 仕様の式を評価するときの既定のビット幅。C++ の型より十分に広く取ることで、
# `a + b <= INT_MAX` のような「桁あふれしない整数」としての解釈を実現する。
# 実際の幅は対象の型に合わせて Verifier が決める（広すぎると除算が重くなる）。
DEFAULT_SPEC_WIDTH = 64


def _zero_offset() -> z3.ExprRef:
    return z3.BitVecVal(0, 64)


# --- 未定義動作の記録 ------------------------------------------------------


@dataclass
class Obligation:
    """「この条件が成り立たなければならない」という証明義務。"""

    kind: str  # ub の種別、または ensures
    message: str
    condition: z3.BoolRef  # 成り立つべき条件
    path: z3.BoolRef
    detail: str = ""


# --- 記号実行の状態 --------------------------------------------------------


@dataclass
class State:
    pc: list = field(default_factory=list)
    vals: dict[str, Value] = field(default_factory=dict)
    data: dict[int, z3.ExprRef] = field(default_factory=dict)  # cell -> Array(idx, bv)
    init: dict[int, z3.ExprRef] = field(default_factory=dict)  # cell -> Array(idx, bool)
    names: dict[str, int] = field(default_factory=dict)  # 変数名 -> cell
    status: str = "run"  # run / return / break / continue
    retval: Value | None = None

    def fork(self) -> "State":
        return State(
            pc=list(self.pc),
            vals=dict(self.vals),
            data=dict(self.data),
            init=dict(self.init),
            names=dict(self.names),
            status=self.status,
            retval=self.retval,
        )

    @property
    def path(self) -> z3.BoolRef:
        return z3.And(*self.pc) if self.pc else z3.BoolVal(True)


# --- 検証器 ----------------------------------------------------------------


class Verifier:
    def __init__(
        self,
        module: Module,
        env: Environment,
        *,
        default_unroll: int = 8,
        specs: dict[str, spec_mod.FunctionSpec] | None = None,
    ):
        self.module = module
        self.env = env
        self.aliases = module.aliases
        self.default_unroll = default_unroll
        # 呼び出し先の契約。呼び出し側では、事前条件を証明義務に、事後条件を
        # 仮定に変える（モジュラ検証）。
        self.specs: dict[str, spec_mod.FunctionSpec] = specs or {}
        self.assumed_calls: list[str] = []
        # 契約が無いまま呼んだ関数。(シンボル, 本体が無いか)
        self.unchecked_calls: list[tuple[str, bool]] = []

        self.cells: dict[int, Cell] = {}
        self.obligations: list[Obligation] = []
        self.warnings: list[str] = []
        self._counter = 0
        self._loop_counter = 0
        self.spec_width = self._choose_spec_width()
        self.entry_values: dict[str, Value] = {}
        self.fspec: spec_mod.FunctionSpec | None = None
        self._result_names: set[str] = {"result"}

    # -- 補助 --------------------------------------------------------------

    def _choose_spec_width(self) -> int:
        """仕様式の評価に使うビット幅を、現れる整数型から決める。"""
        widths = [32]
        for text in list(self.aliases.values()) + list(self.aliases.keys()):
            m = re.fullmatch(r"!cir\.int<[su],\s*(\d+)>", text.strip())
            if m:
                widths.append(int(m.group(1)))
        return max(DEFAULT_SPEC_WIDTH, 2 * max(widths))

    def fresh(self, prefix: str) -> str:
        self._counter += 1
        return f"{prefix}!{self._counter}"

    def ty(self, text: str) -> Type:
        return parse_type(text, self.aliases)

    def new_cell(self, name: str, elem_ty: Type, count: int | None, *, external: bool = False) -> int:
        ident = len(self.cells)
        self.cells[ident] = Cell(ident, name, elem_ty, count, external)
        return ident

    def bv_sort(self, ty: Type) -> z3.SortRef:
        if isinstance(ty, IntType):
            return z3.BitVecSort(ty.width)
        if isinstance(ty, BoolType):
            return z3.BitVecSort(8)  # bool の記憶域表現
        if isinstance(ty, PtrType):
            return z3.BitVecSort(self.env.target.pointer_width)
        raise UnsupportedConstruct(f"記憶域に置けない型: {ty}")

    def require(self, state: State, condition, kind: str, message: str, detail: str = "") -> None:
        """未定義動作を避けるための証明義務を積む。

        単純化して恒真になる条件（添字が定数のスカラー変数へのアクセスなど）は
        積まない。報告を読みやすくするためで、健全性は損なわない。
        """
        if not isinstance(condition, bool):
            simplified = z3.simplify(condition)
            if z3.is_true(simplified):
                return
            condition = simplified
        self.obligations.append(
            Obligation(kind=kind, message=message, condition=condition, path=state.path, detail=detail)
        )

    @staticmethod
    def _infer_param_names(func: Func) -> dict[str, str]:
        """`cir.store %argN, %cell` と alloca 名から引数名を復元する。"""
        alloca_names: dict[str, str] = {}
        out: dict[str, str] = {}
        for op in func.body:
            if op.name == "cir.alloca" and op.results:
                m = re.search(r'cir\.alloca\s+"([^"]*)"', op.header)
                if m:
                    alloca_names[op.results[0]] = m.group(1)
            elif op.name == "cir.store" and len(op.operands) >= 2:
                src, dst = op.operands[0], op.operands[1]
                if src.startswith("%arg") and dst in alloca_names:
                    out[src] = alloca_names[dst]
        return out

    # -- 記憶域 ------------------------------------------------------------

    def alloc_state_cell(self, state: State, cell: int, *, initialized: bool) -> None:
        c = self.cells[cell]
        sort = self.bv_sort(c.elem_ty)
        data = z3.Array(self.fresh(f"mem.{c.name}"), IDX, sort)
        state.data[cell] = data
        state.init[cell] = z3.K(IDX, z3.BoolVal(initialized))

    def load_mem(self, state: State, place: Place, ty: Type) -> Value:
        cell = self.cells[place.cell]
        raw = z3.Select(state.data[place.cell], place.offset)
        if isinstance(ty, BoolType):
            return Value(ty, raw != 0)
        return Value(ty, raw)

    def store_mem(self, state: State, place: Place, value: Value) -> None:
        raw = value.expr
        if isinstance(value.ty, BoolType):
            raw = z3.If(raw, z3.BitVecVal(1, 8), z3.BitVecVal(0, 8))
        state.data[place.cell] = z3.Store(state.data[place.cell], place.offset, raw)
        state.init[place.cell] = z3.Store(state.init[place.cell], place.offset, z3.BoolVal(True))

    def check_bounds(self, state: State, place: Place, op: Op) -> None:
        cell = self.cells[place.cell]
        if cell.count is None:
            return  # 大きさが分からない外部の記憶域は、仕様で保証してもらう
        off = place.offset
        in_range = z3.And(
            z3.UGE(off, z3.BitVecVal(0, 64)), z3.ULT(off, z3.BitVecVal(cell.count, 64))
        )
        self.require(
            state,
            in_range,
            "out-of-bounds",
            f"`{cell.name}` の範囲外アクセス（要素数 {cell.count}）",
            op.header.strip(),
        )

    # -- 式の評価（CIR の値） ----------------------------------------------

    def value_of(self, state: State, name: str) -> Value:
        if name not in state.vals:
            raise UnsupportedConstruct(f"未定義の SSA 値 {name}")
        return state.vals[name]

    def as_bool(self, value: Value):
        if isinstance(value.ty, BoolType):
            return value.expr
        if isinstance(value.ty, IntType):
            return value.expr != 0
        raise UnsupportedConstruct(f"真偽値にできない型: {value.ty}")

    # -- 関数の検証 --------------------------------------------------------

    def run_function(self, func: Func, fspec: spec_mod.FunctionSpec | None) -> "FunctionResult":
        self.obligations = []
        self.warnings = []
        self.assumed_calls = []
        self.unchecked_calls = []
        self.cells = {}
        self._counter = 0
        self._loop_counter = 0
        self._result_names = {"result"}

        state = State()
        entry_values: dict[str, Value] = {}

        # 引数を記号値として用意する。仕様ファイルに引数名が無い場合は、CIR の
        # alloca 名（ソースの変数名が残っている）から引数名を復元する。
        param_names = [n for n in (fspec.param_names if fspec else []) if n]
        inferred = self._infer_param_names(func)
        for index, (ssa, tytext) in enumerate(func.params):
            ty = self.ty(tytext)
            if index < len(param_names):
                pname = param_names[index]
            else:
                pname = inferred.get(ssa) or f"arg{index}"
            if isinstance(ty, IntType):
                expr = z3.BitVec(f"{pname}", ty.width)
                value = Value(ty, expr)
            elif isinstance(ty, BoolType):
                value = Value(ty, z3.Bool(f"{pname}"))
            elif isinstance(ty, PtrType):
                # 指す先は大きさ不明の外部記憶域とする。
                cell = self.new_cell(pname, ty.pointee, None, external=True)
                self.alloc_state_cell(state, cell, initialized=True)
                value = Value(ty, Place(cell, _zero_offset()))
            else:
                raise UnsupportedConstruct(f"引数の型 {ty} には対応していない")
            state.vals[ssa] = value
            entry_values[pname] = value

        self.entry_values = entry_values
        self.fspec = fspec

        # 事前条件を仮定する。
        if fspec:
            for clause in fspec.of_kind("requires"):
                state.pc.append(self.eval_spec(clause.expr, state, None))
            for clause in fspec.of_kind("assume"):
                state.pc.append(self.eval_spec(clause.expr, state, None))

        finals = self.exec_ops(func.body, [state])

        # 事後条件を各パスで確かめる。
        if fspec:
            for st in finals:
                for clause in fspec.of_kind("ensures"):
                    self._result_names = {"result"}
                    if clause.result_name:
                        self._result_names.add(clause.result_name)
                    cond = self.eval_spec(clause.expr, st, st.retval)
                    self.obligations.append(
                        Obligation(
                            kind="ensures",
                            message=f"事後条件 `{clause.source}`",
                            condition=cond,
                            path=st.path,
                            detail=f"{clause.line} 行目",
                        )
                    )

        return FunctionResult(
            func=func,
            states=finals,
            obligations=list(self.obligations),
            warnings=list(self.warnings),
            assumed_calls=sorted(set(self.assumed_calls)),
            unchecked_calls=sorted(set(self.unchecked_calls)),
        )

    # -- 演算列の実行 ------------------------------------------------------

    def exec_ops(self, ops: list[Op], states: list[State]) -> list[State]:
        for op in ops:
            next_states: list[State] = []
            for st in states:
                if st.status != "run":
                    next_states.append(st)
                    continue
                next_states.extend(self.exec_op(op, st))
            states = next_states
        return states

    def exec_op(self, op: Op, state: State) -> list[State]:
        handler = getattr(self, "op_" + op.name.replace(".", "_"), None)
        if handler is None:
            raise UnsupportedConstruct(f"未対応の演算 `{op.name}`: {op.header.strip()}")
        result = handler(op, state)
        if result is None:
            return [state]
        if isinstance(result, State):
            return [result]
        return result

    # ---- 記憶域 ----------------------------------------------------------

    def op_cir_alloca(self, op: Op, state: State):

        m = re.search(r'cir\.alloca\s+"([^"]*)"', op.header)
        name = m.group(1) if m else self.fresh("tmp")
        tym = re.search(r":\s*(!cir\.ptr<.*?>)\s*$", op.header.strip())
        if tym is None:
            tym = re.search(r":\s*(!cir\.ptr<.*>)", op.header)
        ptr_ty = self.ty(tym.group(1))
        assert isinstance(ptr_ty, PtrType)
        pointee = ptr_ty.pointee

        if isinstance(pointee, ArrayType):
            cell = self.new_cell(name, pointee.element, pointee.count)
        else:
            cell = self.new_cell(name, pointee, 1)

        # `init` が付いていれば、この後すぐ初期化されることが保証されている。
        initialized = bool(__import__("re").search(r"\binit\b", op.header))
        self.alloc_state_cell(state, cell, initialized=initialized)

        state.names[name] = cell
        state.vals[op.results[0]] = Value(PtrType(pointee), Place(cell, _zero_offset()))
        return None

    def op_cir_store(self, op: Op, state: State):
        value = self.value_of(state, op.operands[0])
        ptr = self.value_of(state, op.operands[1])
        assert isinstance(ptr.expr, Place)
        self.check_bounds(state, ptr.expr, op)
        self.store_mem(state, ptr.expr, value)
        return None

    def op_cir_load(self, op: Op, state: State):
        ptr = self.value_of(state, op.operands[0])
        assert isinstance(ptr.expr, Place), f"ポインタでない値から読み出している: {op.header}"
        place = ptr.expr
        cell = self.cells[place.cell]
        self.check_bounds(state, place, op)

        # 不定値の読み出しを検出する。
        if not cell.external:
            kind = (
                "uninitialized-read"
                if self.env.language.uninitialized_read_is_ub
                else "erroneous-read"
            )
            self.require(
                state,
                z3.Select(state.init[place.cell], place.offset),
                kind,
                f"未初期化の `{cell.name}` を読み出している",
                op.header.strip(),
            )

        ty = cell.elem_ty
        if isinstance(ty, PtrType):
            raise UnsupportedConstruct("ポインタ値の読み出しは Place の再構成が必要")
        state.vals[op.results[0]] = self.load_mem(state, place, ty)
        return None

    def op_cir_const(self, op: Op, state: State):

        header = op.header
        m = re.search(r"#cir\.int<(-?\d+)>\s*:\s*(\S+)", header)
        if m:
            ty = self.ty(m.group(2))
            assert isinstance(ty, IntType)
            state.vals[op.results[0]] = Value(ty, z3.BitVecVal(int(m.group(1)), ty.width))
            return None
        if "#true" in header or "#cir.bool<true>" in header:
            state.vals[op.results[0]] = Value(BoolType(), z3.BoolVal(True))
            return None
        if "#false" in header or "#cir.bool<false>" in header:
            state.vals[op.results[0]] = Value(BoolType(), z3.BoolVal(False))
            return None
        raise UnsupportedConstruct(f"未対応の定数: {header.strip()}")

    # ---- 算術 ------------------------------------------------------------

    def _int_operands(self, op: Op, state: State) -> tuple[Value, Value, IntType]:
        a = self.value_of(state, op.operands[0])
        b = self.value_of(state, op.operands[1])
        ty = a.ty
        if not isinstance(ty, IntType):
            raise UnsupportedConstruct(f"整数でない被演算子: {ty}")
        return a, b, ty

    def _arith(self, op: Op, state: State, kind: str):
        a, b, ty = self._int_operands(op, state)
        has_nsw = " nsw" in op.header
        has_nuw = " nuw" in op.header

        x, y = a.expr, b.expr
        if kind == "add":
            result = x + y
            no_over = z3.And(z3.BVAddNoOverflow(x, y, True), z3.BVAddNoUnderflow(x, y))
        elif kind == "sub":
            result = x - y
            no_over = z3.And(z3.BVSubNoOverflow(x, y), z3.BVSubNoUnderflow(x, y, True))
        elif kind == "mul":
            result = x * y
            no_over = z3.And(z3.BVMulNoOverflow(x, y, True), z3.BVMulNoUnderflow(x, y))
        else:  # pragma: no cover
            raise UnsupportedConstruct(kind)

        if ty.signed and has_nsw and self.env.language.signed_overflow_is_ub:
            jp = {"add": "加算", "sub": "減算", "mul": "乗算"}[kind]
            self.require(
                state,
                no_over,
                "signed-overflow",
                f"符号付き整数の{jp}によるオーバーフロー（{ty}）",
                op.header.strip(),
            )
        elif not ty.signed and has_nuw:
            no_u = {
                "add": z3.BVAddNoOverflow(x, y, False),
                "sub": z3.BVSubNoUnderflow(x, y, False),
                "mul": z3.BVMulNoOverflow(x, y, False),
            }[kind]
            self.require(state, no_u, "unsigned-overflow", f"符号なし整数演算 `{kind}` の桁あふれ", op.header.strip())

        state.vals[op.results[0]] = Value(ty, result)
        return None

    def op_cir_add(self, op: Op, state: State):
        return self._arith(op, state, "add")

    def op_cir_sub(self, op: Op, state: State):
        return self._arith(op, state, "sub")

    def op_cir_mul(self, op: Op, state: State):
        return self._arith(op, state, "mul")

    def _div_like(self, op: Op, state: State, kind: str):
        a, b, ty = self._int_operands(op, state)
        x, y = a.expr, b.expr

        symbol = "/" if kind == "div" else "%"
        self.require(
            state, y != 0, "division-by-zero", f"0 による{'除算' if kind == 'div' else '剰余算'}", op.header.strip()
        )
        if ty.signed:
            self.require(
                state,
                z3.Not(z3.And(x == z3.BitVecVal(ty.min_value, ty.width), y == z3.BitVecVal(-1, ty.width))),
                "signed-overflow",
                f"`{ty.min_value} {symbol} -1` は {ty} で表現できない",
                op.header.strip(),
            )
            result = x / y if kind == "div" else z3.SRem(x, y)
        else:
            result = z3.UDiv(x, y) if kind == "div" else z3.URem(x, y)
        state.vals[op.results[0]] = Value(ty, result)
        return None

    def op_cir_div(self, op: Op, state: State):
        return self._div_like(op, state, "div")

    def op_cir_rem(self, op: Op, state: State):
        return self._div_like(op, state, "rem")

    def op_cir_minus(self, op: Op, state: State):
        a = self.value_of(state, op.operands[0])
        ty = a.ty
        if not isinstance(ty, IntType):
            raise UnsupportedConstruct(f"単項 - の被演算子が整数でない: {ty}")
        if ty.signed and " nsw" in op.header:
            self.require(
                state,
                a.expr != z3.BitVecVal(ty.min_value, ty.width),
                "signed-overflow",
                f"`-({ty.min_value})` は {ty} で表現できない",
                op.header.strip(),
            )
        state.vals[op.results[0]] = Value(ty, -a.expr)
        return None

    def op_cir_plus(self, op: Op, state: State):
        state.vals[op.results[0]] = self.value_of(state, op.operands[0])
        return None

    def _step(self, op: Op, state: State, delta: int):
        a = self.value_of(state, op.operands[0])
        ty = a.ty
        assert isinstance(ty, IntType)
        one = z3.BitVecVal(delta, ty.width)
        if ty.signed and " nsw" in op.header:
            if delta > 0:
                cond = z3.BVAddNoOverflow(a.expr, one, True)
            else:
                cond = z3.BVAddNoUnderflow(a.expr, one)
            self.require(
                state,
                cond,
                "signed-overflow",
                f"{'インクリメント' if delta > 0 else 'デクリメント'}による符号付きオーバーフロー（{ty}）",
                op.header.strip(),
            )
        state.vals[op.results[0]] = Value(ty, a.expr + one)
        return None

    def op_cir_inc(self, op: Op, state: State):
        return self._step(op, state, 1)

    def op_cir_dec(self, op: Op, state: State):
        return self._step(op, state, -1)

    # ---- ビット演算・シフト ----------------------------------------------

    def op_cir_and(self, op: Op, state: State):
        a, b, ty = self._int_operands(op, state)
        state.vals[op.results[0]] = Value(ty, a.expr & b.expr)
        return None

    def op_cir_or(self, op: Op, state: State):
        a, b, ty = self._int_operands(op, state)
        state.vals[op.results[0]] = Value(ty, a.expr | b.expr)
        return None

    def op_cir_xor(self, op: Op, state: State):
        a, b, ty = self._int_operands(op, state)
        state.vals[op.results[0]] = Value(ty, a.expr ^ b.expr)
        return None

    def op_cir_not(self, op: Op, state: State):
        a = self.value_of(state, op.operands[0])
        if isinstance(a.ty, BoolType):
            state.vals[op.results[0]] = Value(BoolType(), z3.Not(self.as_bool(a)))
        else:
            state.vals[op.results[0]] = Value(a.ty, ~a.expr)
        return None

    def op_cir_shift(self, op: Op, state: State):

        left = "left" in op.header.split("(", 1)[1].split(",", 1)[0]
        a = self.value_of(state, op.operands[0])
        b = self.value_of(state, op.operands[1])
        ty = a.ty
        assert isinstance(ty, IntType) and isinstance(b.ty, IntType)

        width = ty.width
        amount = b.expr
        # シフト量は左辺の型に合わせて幅をそろえる。
        if b.ty.width < width:
            amount = z3.ZeroExt(width - b.ty.width, amount) if not b.ty.signed else z3.SignExt(width - b.ty.width, amount)
        elif b.ty.width > width:
            amount = z3.Extract(width - 1, 0, amount)

        # シフト量の範囲（どの言語バージョンでも未定義動作）
        if b.ty.signed:
            self.require(
                state,
                amount >= 0,
                "shift-amount",
                "シフト量が負である",
                op.header.strip(),
            )
        self.require(
            state,
            z3.ULT(amount, z3.BitVecVal(width, width)),
            "shift-amount",
            f"シフト量が型の幅 {width} 以上である",
            op.header.strip(),
        )

        if left:
            if ty.signed and self.env.language.left_shift_of_negative_is_ub:
                self.require(
                    state,
                    a.expr >= 0,
                    "shift-negative",
                    f"負の値の左シフト（{self.env.language.std} では未定義動作）",
                    op.header.strip(),
                )
            if ty.signed and self.env.language.left_shift_overflow_is_ub:
                # a * 2^n が型に収まること。
                wide = z3.SignExt(width, a.expr)
                shifted = wide << z3.SignExt(width, amount)
                self.require(
                    state,
                    z3.And(
                        shifted <= z3.BitVecVal(ty.max_value, width * 2),
                        shifted >= z3.BitVecVal(ty.min_value, width * 2),
                    ),
                    "shift-overflow",
                    f"左シフトの結果が {ty} で表現できない（{self.env.language.std} では未定義動作）",
                    op.header.strip(),
                )
            result = a.expr << amount
        else:
            result = a.expr >> amount if ty.signed else z3.LShR(a.expr, amount)

        state.vals[op.results[0]] = Value(ty, result)
        return None

    # ---- 比較・変換 ------------------------------------------------------

    def op_cir_cmp(self, op: Op, state: State):

        m = re.search(r"cir\.cmp\s+(\w+)", op.header)
        kind = m.group(1)
        a = self.value_of(state, op.operands[0])
        b = self.value_of(state, op.operands[1])

        if isinstance(a.ty, BoolType):
            x, y = self.as_bool(a), self.as_bool(b)
            table = {"eq": x == y, "ne": x != y}
        elif isinstance(a.ty, PtrType):
            x, y = a.expr, b.expr
            if not (isinstance(x, Place) and isinstance(y, Place)):
                raise UnsupportedConstruct("ポインタ比較の被演算子が場所でない")
            same = z3.BoolVal(x.cell == y.cell)
            table = {
                "eq": z3.And(same, x.offset == y.offset),
                "ne": z3.Or(z3.Not(same), x.offset != y.offset),
            }
        else:
            ty = a.ty
            assert isinstance(ty, IntType)
            x, y = a.expr, b.expr
            if ty.signed:
                table = {
                    "lt": x < y,
                    "le": x <= y,
                    "gt": x > y,
                    "ge": x >= y,
                    "eq": x == y,
                    "ne": x != y,
                }
            else:
                table = {
                    "lt": z3.ULT(x, y),
                    "le": z3.ULE(x, y),
                    "gt": z3.UGT(x, y),
                    "ge": z3.UGE(x, y),
                    "eq": x == y,
                    "ne": x != y,
                }
        if kind not in table:
            raise UnsupportedConstruct(f"未対応の比較 `{kind}`")
        state.vals[op.results[0]] = Value(BoolType(), table[kind])
        return None

    def op_cir_cast(self, op: Op, state: State):

        m = re.search(r"cir\.cast\s+(\w+)\s+(%[\w.]+)\s*:\s*(\S+)\s*->\s*(\S+)", op.header)
        if m is None:
            raise UnsupportedConstruct(f"読み取れない cast: {op.header.strip()}")
        kind, _, src_text, dst_text = m.groups()
        src_ty = self.ty(src_text)
        dst_ty = self.ty(dst_text)
        value = self.value_of(state, op.operands[0])

        if kind == "integral":
            assert isinstance(src_ty, IntType) and isinstance(dst_ty, IntType)
            x = value.expr
            if dst_ty.width > src_ty.width:
                x = z3.SignExt(dst_ty.width - src_ty.width, x) if src_ty.signed else z3.ZeroExt(dst_ty.width - src_ty.width, x)
            elif dst_ty.width < src_ty.width:
                x = z3.Extract(dst_ty.width - 1, 0, x)
            state.vals[op.results[0]] = Value(dst_ty, x)
            return None

        if kind == "int_to_bool":
            state.vals[op.results[0]] = Value(BoolType(), value.expr != 0)
            return None

        if kind == "bool_to_int":
            assert isinstance(dst_ty, IntType)
            state.vals[op.results[0]] = Value(
                dst_ty,
                z3.If(self.as_bool(value), z3.BitVecVal(1, dst_ty.width), z3.BitVecVal(0, dst_ty.width)),
            )
            return None

        if kind in ("bitcast", "array_to_ptrdecay"):
            state.vals[op.results[0]] = Value(dst_ty, value.expr)
            return None

        raise UnsupportedConstruct(f"未対応の cast 種別 `{kind}`")

    # ---- ポインタ --------------------------------------------------------

    def op_cir_ptr_stride(self, op: Op, state: State):
        base = self.value_of(state, op.operands[0])
        idx = self.value_of(state, op.operands[1])
        place = base.expr
        assert isinstance(place, Place)
        off = idx.expr
        if isinstance(idx.ty, IntType) and idx.ty.width < 64:
            off = z3.SignExt(64 - idx.ty.width, off) if idx.ty.signed else z3.ZeroExt(64 - idx.ty.width, off)
        state.vals[op.results[0]] = Value(base.ty, Place(place.cell, place.offset + off))
        return None

    def op_cir_get_element(self, op: Op, state: State):
        return self.op_cir_ptr_stride(op, state)

    # ---- 制御フロー ------------------------------------------------------

    def op_cir_scope(self, op: Op, state: State):
        saved = dict(state.names)
        states = self.exec_ops(op.region(0), [state])
        for st in states:
            # スコープを抜けたら、内側で宣言された名前は見えなくなる。
            st.names = {k: v for k, v in st.names.items() if k in saved}
            st.names.update({k: v for k, v in saved.items()})
        return states

    def op_cir_if(self, op: Op, state: State):
        cond = self.as_bool(self.value_of(state, op.operands[0]))
        out: list[State] = []

        then_state = state.fork()
        then_state.pc.append(cond)
        if self._satisfiable(then_state.pc):
            out.extend(self.exec_ops(op.region(0), [then_state]))

        else_ops = op.region("else") if op.has_region("else") else []
        else_state = state.fork()
        else_state.pc.append(z3.Not(cond))
        if self._satisfiable(else_state.pc):
            out.extend(self.exec_ops(else_ops, [else_state]) if else_ops else [else_state])
        return out

    def op_cir_ternary(self, op: Op, state: State):
        cond = self.as_bool(self.value_of(state, op.operands[0]))
        out: list[State] = []
        for branch_cond, region in ((cond, "true"), (z3.Not(cond), "false")):
            st = state.fork()
            st.pc.append(branch_cond)
            if not self._satisfiable(st.pc):
                continue
            ops = op.region(region)
            results = self.exec_ops(ops, [st])
            for r in results:
                # cir.yield が結果を `__yield__` に残す。
                if "__yield__" in r.vals and op.results:
                    r.vals[op.results[0]] = r.vals.pop("__yield__")
                out.append(r)
        return out

    def op_cir_yield(self, op: Op, state: State):
        if op.operands:
            state.vals["__yield__"] = self.value_of(state, op.operands[0])
        return None

    def op_cir_condition(self, op: Op, state: State):
        state.vals["__condition__"] = self.value_of(state, op.operands[0])
        return None

    def op_cir_break(self, op: Op, state: State):
        state.status = "break"
        return None

    def op_cir_continue(self, op: Op, state: State):
        state.status = "continue"
        return None

    def op_cir_return(self, op: Op, state: State):
        state.status = "return"
        if op.operands:
            state.retval = self.value_of(state, op.operands[0])
        return None

    def op_cir_trap(self, op: Op, state: State):
        self.require(state, z3.BoolVal(False), "unreachable", "到達してはいけない箇所に到達した", op.header.strip())
        state.status = "return"
        return None

    def op_cir_unreachable(self, op: Op, state: State):
        return self.op_cir_trap(op, state)

    # ---- 関数呼び出し ----------------------------------------------------

    def op_cir_call(self, op: Op, state: State):
        m = re.search(r"cir\.call\s+@([\w.$]+)\(", op.header)
        if m is None:
            raise UnsupportedConstruct(f"読み取れない呼び出し: {op.header.strip()}")
        symbol = m.group(1)

        # 戻り値の型を呼び出しの型注釈から取る。
        ret_ty: Type | None = None
        rm = re.search(r"->\s*\(\s*(![\w.<>, ]+?)\s*(?:\{[^}]*\})?\s*\)\s*$", op.header.strip())
        if rm:
            ret_ty = self.ty(rm.group(1))

        args = [self.value_of(state, name) for name in op.operands]
        callee_spec = self.specs.get(symbol)
        callee = self.module.funcs.get(symbol)

        if any(isinstance(a.ty, PtrType) for a in args):
            raise UnsupportedConstruct(
                f"`{symbol}` へのポインタ引数の受け渡しには対応していない"
                "（呼び出し先が指す先を書き換えうるため）"
            )

        # 戻り値は未知の値として置く。
        result: Value | None = None
        if ret_ty is not None and not isinstance(ret_ty, VoidType) and op.results:
            if isinstance(ret_ty, IntType):
                result = Value(ret_ty, z3.BitVec(self.fresh(f"call.{symbol}"), ret_ty.width))
            elif isinstance(ret_ty, BoolType):
                result = Value(ret_ty, z3.Bool(self.fresh(f"call.{symbol}")))
            else:
                raise UnsupportedConstruct(f"`{symbol}` の戻り値の型 {ret_ty} には対応していない")
            state.vals[op.results[0]] = result

        if callee_spec is None:
            # 契約が無い関数。戻り値を未知のままにするのは健全だが、呼び出し先で
            # 未定義動作が起きないことは何も言えないので、その旨を記録する。
            self.unchecked_calls.append((symbol, callee is None or not callee.body))
            return None

        bindings = self._callee_bindings(symbol, callee, callee_spec, args)

        # 呼び出し側の義務: 呼び出し先の事前条件を満たすこと。
        for clause in callee_spec.of_kind("requires"):
            self.obligations.append(
                Obligation(
                    kind="call-precondition",
                    message=f"`{callee_spec.name}` の事前条件 `{clause.source}` を呼び出し前に満たす",
                    condition=self.eval_spec(clause.expr, state, None, bindings=bindings, local_scope=False),
                    path=state.path,
                    detail=op.header.strip(),
                )
            )

        # 呼び出し側の仮定: 呼び出し先の事後条件。
        for clause in callee_spec.of_kind("ensures"):
            names = {"result"}
            if clause.result_name:
                names.add(clause.result_name)
            saved = self._result_names
            self._result_names = names
            try:
                state.pc.append(
                    self.eval_spec(clause.expr, state, result, bindings=bindings, local_scope=False)
                )
            finally:
                self._result_names = saved

        self.assumed_calls.append(callee_spec.name)
        return None

    def _callee_bindings(
        self,
        symbol: str,
        callee: Func | None,
        callee_spec: spec_mod.FunctionSpec,
        args: list[Value],
    ) -> dict[str, Value]:
        """呼び出し先の仮引数名と実引数を対応づける。"""
        names = [n for n in callee_spec.param_names if n]
        if len(names) < len(args) and callee is not None:
            inferred = self._infer_param_names(callee)
            names = [inferred.get(ssa, f"arg{i}") for i, (ssa, _) in enumerate(callee.params)]
        if len(names) < len(args):
            raise UnsupportedConstruct(f"`{symbol}` の仮引数名が分からないため契約を適用できない")
        return {name: value for name, value in zip(names, args)}

    # ---- ループ ----------------------------------------------------------

    def _loop_regions(self, op: Op) -> tuple[list[Op], list[Op], list[Op]]:
        """ループ演算から (条件, 本体, 更新) のリージョンを取り出す。"""
        if op.name == "cir.for":
            return op.region("cond"), op.region("body"), op.region("step")
        if op.name == "cir.while":
            return op.region(0), op.region(1), []
        if op.name == "cir.do":
            return op.region(1), op.region(0), []
        raise UnsupportedConstruct(f"未対応のループ `{op.name}`")

    def op_cir_for(self, op: Op, state: State):
        return self._exec_loop(op, state)

    def op_cir_while(self, op: Op, state: State):
        return self._exec_loop(op, state)

    def op_cir_do(self, op: Op, state: State):
        return self._exec_loop(op, state, do_while=True)

    def _exec_loop(self, op: Op, state: State, *, do_while: bool = False) -> list[State]:
        index = self._loop_counter
        self._loop_counter += 1
        invariants = self.fspec.invariants_for(index) if self.fspec else []
        if invariants:
            return self._loop_with_invariant(op, state, invariants, index, do_while=do_while)
        return self._loop_unrolled(op, state, do_while=do_while)

    def _eval_cond_region(self, cond_ops: list[Op], states: list[State]) -> list[tuple[State, z3.BoolRef]]:
        out = []
        for st in self.exec_ops(cond_ops, states):
            value = st.vals.get("__condition__")
            if value is None:
                raise UnsupportedConstruct("ループ条件 (`cir.condition`) が見つからない")
            out.append((st, self.as_bool(value)))
        return out

    def _loop_unrolled(self, op: Op, state: State, *, do_while: bool) -> list[State]:
        cond_ops, body_ops, step_ops = self._loop_regions(op)
        limit = (self.fspec.unroll if self.fspec and self.fspec.unroll is not None else self.default_unroll)

        exits: list[State] = []
        actives = [state]
        for iteration in range(limit):
            next_actives: list[State] = []
            for st in actives:
                if do_while and iteration == 0:
                    pairs = [(st, z3.BoolVal(True))]
                else:
                    pairs = self._eval_cond_region(cond_ops, [st.fork()])
                for cst, cond in pairs:
                    exit_state = cst.fork()
                    exit_state.pc.append(z3.Not(cond))
                    if self._satisfiable(exit_state.pc):
                        exits.append(exit_state)

                    enter = cst.fork()
                    enter.pc.append(cond)
                    if not self._satisfiable(enter.pc):
                        continue
                    for bst in self.exec_ops(body_ops, [enter]):
                        if bst.status == "return":
                            exits.append(bst)
                            continue
                        if bst.status == "break":
                            bst.status = "run"
                            exits.append(bst)
                            continue
                        bst.status = "run"
                        for sst in self.exec_ops(step_ops, [bst]) if step_ops else [bst]:
                            if sst.status == "return":
                                exits.append(sst)
                            else:
                                sst.status = "run"
                                next_actives.append(sst)
            actives = next_actives
            if not actives:
                break

        if actives:
            self.warnings.append(
                f"`{op.name}` を {limit} 回展開しても終わらないパスがある。"
                "`invariant` を与えるか `unroll` を増やすこと（この範囲の検証結果は限定的）。"
            )
        return exits

    def _collect_assigned_cells(self, ops: list[Op], state: State) -> set[int]:
        """リージョン内で書き換えられる記憶域セルを集める。"""
        found: set[int] = set()

        def walk(op_list: list[Op]) -> None:
            for op in op_list:
                if op.name == "cir.store":
                    target = op.operands[1] if len(op.operands) > 1 else None
                    value = state.vals.get(target) if target else None
                    if value is not None and isinstance(value.expr, Place):
                        found.add(value.expr.cell)
                    else:
                        # 書き込み先が追えない場合は安全側に倒す。
                        raise UnsupportedConstruct(
                            "ループ本体の書き込み先が特定できないため、不変条件による検証ができない"
                        )
                for region in op.regions:
                    walk(region.ops)

        walk(ops)
        return found

    def _loop_with_invariant(
        self,
        op: Op,
        state: State,
        invariants: list[spec_mod.Clause],
        index: int,
        *,
        do_while: bool,
    ) -> list[State]:
        cond_ops, body_ops, step_ops = self._loop_regions(op)

        # (1) ループ開始時に不変条件が成り立つこと。
        for clause in invariants:
            self.obligations.append(
                Obligation(
                    kind="invariant-entry",
                    message=f"ループ {index} の不変条件 `{clause.source}` が初回到達時に成立する",
                    condition=self.eval_spec(clause.expr, state, None),
                    path=state.path,
                    detail=f"{clause.line} 行目",
                )
            )

        # (2) 任意の反復の先頭を表す状態を作る。書き換えられるセルを未知の値に置く。
        assigned = self._collect_assigned_cells(body_ops + step_ops, state)
        arbitrary = state.fork()
        arbitrary.pc = list(state.pc)
        for cell in assigned:
            c = self.cells[cell]
            arbitrary.data[cell] = z3.Array(self.fresh(f"loop{index}.{c.name}"), IDX, self.bv_sort(c.elem_ty))
            arbitrary.init[cell] = z3.K(IDX, z3.BoolVal(True))
        for clause in invariants:
            arbitrary.pc.append(self.eval_spec(clause.expr, arbitrary, None))

        exits: list[State] = []
        for cst, cond in self._eval_cond_region(cond_ops, [arbitrary]):
            # 条件が偽ならループを抜ける。
            exit_state = cst.fork()
            exit_state.pc.append(z3.Not(cond))
            if self._satisfiable(exit_state.pc):
                exits.append(exit_state)

            enter = cst.fork()
            enter.pc.append(cond)
            if not self._satisfiable(enter.pc):
                continue

            for bst in self.exec_ops(body_ops, [enter]):
                if bst.status == "return":
                    exits.append(bst)
                    continue
                if bst.status == "break":
                    bst.status = "run"
                    exits.append(bst)
                    continue
                bst.status = "run"
                for sst in self.exec_ops(step_ops, [bst]) if step_ops else [bst]:
                    if sst.status == "return":
                        exits.append(sst)
                        continue
                    sst.status = "run"
                    # (3) 1反復回したあとも不変条件が保たれること。
                    for clause in invariants:
                        self.obligations.append(
                            Obligation(
                                kind="invariant-preserved",
                                message=f"ループ {index} の不変条件 `{clause.source}` が反復で保たれる",
                                condition=self.eval_spec(clause.expr, sst, None),
                                path=sst.path,
                                detail=f"{clause.line} 行目",
                            )
                        )
        return exits

    # -- 充足可能性の簡易判定 ----------------------------------------------

    def _satisfiable(self, constraints: list) -> bool:
        solver = z3.Solver()
        solver.set("timeout", 5000)
        solver.add(*constraints)
        return solver.check() != z3.unsat

    # -- 仕様の式を Z3 式に変換 --------------------------------------------

    def eval_spec(
        self,
        expr: spec_mod.Expr,
        state: State,
        retval: Value | None,
        *,
        bindings: dict[str, Value] | None = None,
        local_scope: bool = True,
    ):
        """仕様の式を評価する。

        式中の整数は「桁あふれしない整数」として扱いたいので、CIR の値を
        SPEC_WIDTH ビットへ拡張したうえでビットベクタ算術で解釈する。数学的な
        整数（Z3 の Int）を使うとビット演算との混在で解けなくなるため、理論を
        ビットベクタに揃えている。
        """
        node = expr
        recur = lambda e: self.eval_spec(e, state, retval, bindings=bindings, local_scope=local_scope)

        if isinstance(node, spec_mod.Num):
            return z3.BitVecVal(node.value, self.spec_width)

        if isinstance(node, spec_mod.Ref):
            return self._lookup_spec_name(node.name, state, retval, bindings, local_scope)

        if isinstance(node, spec_mod.Unary):
            if node.op == "!":
                return z3.Not(self._to_bool(recur(node.operand)))
            inner = self._to_bv(recur(node.operand))
            return -inner if node.op == "-" else inner

        if isinstance(node, spec_mod.Binary):
            op = node.op
            if op in ("&&", "||"):
                lhs = self._to_bool(recur(node.lhs))
                rhs = self._to_bool(recur(node.rhs))
                return z3.And(lhs, rhs) if op == "&&" else z3.Or(lhs, rhs)

            lhs = recur(node.lhs)
            rhs = recur(node.rhs)
            if op in ("==", "!="):
                if z3.is_bool(lhs) or z3.is_bool(rhs):
                    l, r = self._to_bool(lhs), self._to_bool(rhs)
                else:
                    l, r = self._to_bv(lhs), self._to_bv(rhs)
                return (l == r) if op == "==" else (l != r)

            l, r = self._to_bv(lhs), self._to_bv(rhs)
            table = {
                "+": lambda: l + r,
                "-": lambda: l - r,
                "*": lambda: l * r,
                "/": lambda: self._spec_div(l, r, "/", state),
                "%": lambda: self._spec_div(l, r, "%", state),
                "<<": lambda: l << r,
                ">>": lambda: l >> r,
                "<": lambda: l < r,
                "<=": lambda: l <= r,
                ">": lambda: l > r,
                ">=": lambda: l >= r,
            }
            if op not in table:
                raise UnsupportedConstruct(f"仕様で未対応の演算子 `{op}`")
            return table[op]()

        if isinstance(node, spec_mod.Cond):
            return z3.If(
                self._to_bool(recur(node.cond)),
                recur(node.then),
                recur(node.otherwise),
            )

        if isinstance(node, spec_mod.Call):
            args = [recur(a) for a in node.args]
            if node.name == "abs" and len(args) == 1:
                x = self._to_bv(args[0])
                return z3.If(x >= 0, x, -x)
            if node.name in ("min", "max") and len(args) == 2:
                a, b = self._to_bv(args[0]), self._to_bv(args[1])
                return z3.If(a < b, a, b) if node.name == "min" else z3.If(a < b, b, a)
            raise UnsupportedConstruct(f"仕様で未対応の関数 `{node.name}`")

        raise UnsupportedConstruct(f"仕様で未対応の式 {node}")

    def _spec_div(self, l, r, op: str, state: State):
        """仕様の除算・剰余。

        幅の広いビットベクタのまま除算すると SMT ソルバが解けなくなるため、
        被演算子を対象の型幅へ縮めてから除算する。縮めてよいこと（値がその幅に
        収まること）と、除数が 0 でないことは、そのまま証明義務として積む。

        ただし除数が定数であれば、幅を広げたままでもソルバが扱えるので縮めない
        （`(a + b) / 2` のように、桁あふれしない和を割る書き方を活かすため）。
        """
        if z3.is_bv_value(z3.simplify(r)):
            divisor = z3.simplify(r)
            self.require(state, divisor != 0, "spec-arith", "仕様に書かれた除算の除数が 0 でない")
            return l / divisor if op == "/" else z3.SRem(l, divisor)

        w = self.spec_width // 2
        ext = self.spec_width - w

        narrowed = []
        for role, value in (("被除数", l), ("除数", r)):
            self.require(
                state,
                z3.SignExt(ext, z3.Extract(w - 1, 0, value)) == value,
                "spec-arith",
                f"仕様に書かれた除算の{role}が {w} ビットの範囲に収まる",
            )
            narrowed.append(z3.Extract(w - 1, 0, value))
        x, y = narrowed

        self.require(state, y != 0, "spec-arith", "仕様に書かれた除算の除数が 0 でない")
        self.require(
            state,
            z3.Not(z3.And(x == z3.BitVecVal(-(1 << (w - 1)), w), y == z3.BitVecVal(-1, w))),
            "spec-arith",
            "仕様に書かれた除算がオーバーフローしない",
        )

        result = x / y if op == "/" else z3.SRem(x, y)
        return z3.SignExt(ext, result)

    def _lookup_spec_name(
        self,
        name: str,
        state: State,
        retval: Value | None,
        bindings: dict[str, Value] | None = None,
        local_scope: bool = True,
    ):
        consts = self.env.constants()
        if bindings and name in bindings:
            return self._value_to_bv(bindings[name])
        if name in self._result_names:
            if retval is None:
                raise UnsupportedConstruct("`result` は事後条件でのみ使える")
            return self._value_to_bv(retval)
        if name in ("true", "false"):
            return z3.BoolVal(name == "true")
        if name in consts:
            return z3.BitVecVal(consts[name], self.spec_width)

        # ループ不変条件などでは、現在見えている変数を参照できる。
        # 呼び出し先の契約を評価するときは、呼び出し元の変数は見えない。
        if local_scope and name in state.names:
            cell = state.names[name]
            c = self.cells[cell]
            place = Place(cell, _zero_offset())
            return self._value_to_bv(self.load_mem(state, place, c.elem_ty))

        if local_scope and name in self.entry_values:
            return self._value_to_bv(self.entry_values[name])

        raise UnsupportedConstruct(f"仕様の識別子 `{name}` を解決できない")

    def _value_to_bv(self, value: Value):
        """CIR の値を、仕様で使う幅の広いビットベクタへ持ち上げる。"""
        if isinstance(value.ty, BoolType):
            return self.as_bool(value)
        if isinstance(value.ty, IntType):
            extend = self.spec_width - value.ty.width
            if extend < 0:
                raise UnsupportedConstruct(f"{value.ty} は仕様の幅 {self.spec_width} を超える")
            if extend == 0:
                return value.expr
            return z3.SignExt(extend, value.expr) if value.ty.signed else z3.ZeroExt(extend, value.expr)
        raise UnsupportedConstruct(f"仕様で扱えない値の型: {value.ty}")

    def _to_bv(self, expr):
        if z3.is_bool(expr):
            return z3.If(expr, z3.BitVecVal(1, self.spec_width), z3.BitVecVal(0, self.spec_width))
        return expr

    @staticmethod
    def _to_bool(expr):
        if z3.is_bool(expr):
            return expr
        return expr != 0


@dataclass
class FunctionResult:
    func: Func
    states: list[State]
    obligations: list[Obligation]
    warnings: list[str]
    assumed_calls: list[str] = field(default_factory=list)
    unchecked_calls: list[tuple[str, bool]] = field(default_factory=list)
