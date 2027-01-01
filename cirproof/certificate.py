"""証明の成果物。検証条件を SMT-LIB2 として書き出し、別の処理系で検査し直せる形に残す。

この検証器を信じるには、記号実行が C++ の意味を正しく写していることと、ソルバの
返事が正しいことの両方を信じる必要がある。後者は外せる。ソルバへ渡した問いそのもの
を書き出しておけば、Z3 でも cvc5 でも、別の処理系に同じ問いをかけ直せるからである。

書き出すのは 2 つである。検証条件ごとの `.smt2` と、それを束ねる `manifest.json`。
`.smt2` は「パス条件 ∧ ¬(成り立つべき条件)」を充足不能性の問いとして持ち、通って
いれば `unsat` が返る。マニフェストには、どの関数のどの検査がどのファイルに対応
するか、どの公理を仮定に置いたか、ソルバとソースの同一性（ハッシュ）を書く。

`--recheck` はこのディレクトリだけを読んで検査し直す。記号実行も ClangIR も通さ
ないので、検証器の Python に依存しない。ソースを書き換えればハッシュが合わなく
なり、古い証明が新しいコードの証明として通ることはない。

The proof artifact: verification conditions written out as SMT-LIB2 so another
solver can check them again. Trusting this verifier means trusting both that the
symbolic execution models C++ faithfully and that the solver answered correctly;
writing the queries out removes the second. Each `.smt2` asks whether the path
condition together with the negated obligation is satisfiable - `unsat` means
proved - and `manifest.json` ties the files to functions, kinds, assumed axioms
and the hashes of the source and the solver, so a stale proof cannot pass for a
new one.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path

import z3

from . import __version__
from .axioms import LANGUAGE_AXIOMS

#: マニフェストの版。読み手が形の違いを見分けられるようにする。
FORMAT_VERSION = 1

#: 検証条件に期待する答え。「成り立つべき条件の否定が充足不能」が証明である。
EXPECT_UNSAT = "unsat"
#: 反例が出た検証条件。否定が充足可能であること、つまり反例があることを期待する。
EXPECT_SAT = "sat"
#: 決められなかった検証条件。解き直して何が返っても食い違いとは言えない。
EXPECT_ANY = "any"
#: 公理の無矛盾性の検査。充足不能ならば公理が矛盾しているので、`unsat` 以外を期待する。
EXPECT_NOT_UNSAT = "not-unsat"

#: この検証器が出した答えと、再検査で期待する答えの対応。
EXPECT_FOR_STATUS = {
    "proved": EXPECT_UNSAT,
    "refuted": EXPECT_SAT,
    "unknown": EXPECT_ANY,
}


def _slug(text: str) -> str:
    """ファイル名に使える綴りへ落とす。読めるところは読めるまま残す。"""
    kept = re.sub(r"[^0-9A-Za-z_.-]+", "_", text)
    return kept.strip("_")[:60] or "anon"


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


@dataclass
class Entry:
    """書き出した問い 1 件。"""

    ident: str  # vc-0001 のような通し番号
    file: str  # マニフェストから見た相対パス
    sha256: str
    owner: str  # どの関数・補題のものか
    symbol: str  # マングル名（補題のときは空）
    kind: str  # 証明義務の種別
    message: str
    status: str  # この検証器が出した答え: proved / refuted / unknown
    expect: str  # 再検査で期待する答え
    assumptions: list[str] = field(default_factory=list)
    file_name: str | None = None  # ソースの位置
    line: int | None = None
    column: int | None = None


class Certificate:
    """証明の成果物を 1 つのディレクトリへ書き溜める。"""

    def __init__(
        self,
        directory: Path,
        *,
        source: Path | None = None,
        specs: list[Path] | None = None,
        std: str = "",
        target: str = "",
        axioms: list[str] | None = None,
    ) -> None:
        self.directory = directory
        self.source = source
        # 契約を書いたファイル。証明したのは「このコードがこの契約を満たす」
        # ことなので、どの契約かが分からないと「検証済み」の意味が決まらない。
        # 契約を空にすれば何でも通るのだから、ソースだけ記録しても足りない。
        self.specs = list(specs or [])
        self.std = std
        self.target = target
        # clang へ渡した追加の引数。`-I` や `-D` が違えば、コンパイルされる
        # コードそのものが違う。同じソースでも別の証明になるので記録する。
        self.extra_args: list[str] = []
        # この翻訳単位にあって、検証の対象にしなかった関数。成果物が「この
        # ファイルを検証した」と読まれないように、見ていない範囲も残す。
        self.not_verified: list[str] = []
        self.axiom_idents = list(axioms or [])
        # 検査を緩めたまま書き出したなら、その内容。黙らせた分は確かめて
        # いないので、監査される側の成果物に残す。残さないと、解き直した人が
        # 確かめた範囲を見誤る。
        self.relaxed: list[str] = []
        # 契約に `assume` として置いた、検証しない前提。呼び出し側でも確かめ
        # ないので、証明はこの前提の上に乗っている。成果物に残さないと、
        # 解き直した人には何の上に立った証明か分からない。
        self.assumptions: list[str] = []
        self.entries: list[Entry] = []
        # マングル名 -> 証明できた検証条件の件数。すべて通った関数だけを入れる。
        self.verified: dict[str, int] = {}
        self._used_names: set[str] = set()
        directory.mkdir(parents=True, exist_ok=True)

    # --- 書き出し ---------------------------------------------------------

    def _unique(self, stem: str) -> str:
        name = stem
        n = 2
        while name in self._used_names:
            name = f"{stem}-{n}"
            n += 1
        self._used_names.add(name)
        return name

    def _write(self, stem: str, header: list[str], formulas: list) -> tuple[str, str]:
        """問いを 1 つ書き出し、(相対パス, ハッシュ) を返す。"""
        solver = z3.Solver()
        for formula in formulas:
            solver.add(formula)
        body = solver.to_smt2()
        text = "".join(f"; {line}\n" for line in header) + body
        name = self._unique(stem) + ".smt2"
        (self.directory / name).write_text(text, encoding="utf-8")
        return name, sha256_text(text)

    def record_obligation(
        self,
        *,
        owner: str,
        symbol: str,
        kind: str,
        kind_label: str,
        message: str,
        status: str,
        condition,
        path,
        loc: tuple[str, int, int] | None,
        assumptions: list[tuple[str, object]] | None = None,
    ) -> Entry:
        """検証条件 1 件を書き出す。"""
        names = [label for label, _ in (assumptions or [])]
        header = [
            f"proof_cpp verification condition ({kind})",
            # 目録と同じことを、問いの側にも書いておく。目録だけを書き換えて
            # 「別のソースの証明」「緩めていない証明」に見せかける手を、ここと
            # 突き合わせて捕まえる。問いは 1 件ずつ別のファイルなので、すべてを
            # 揃って書き換えないと辻褄が合わない。
            f"source: {self.source}",
            f"std: {self.std}",
            f"relaxed: {', '.join(self.relaxed) if self.relaxed else 'なし'}",
            f"function: {owner}",
            f"symbol: {symbol}" if symbol else "lemma",
            f"check: {kind_label}",
            f"obligation: {message}",
        ]
        if loc is not None:
            header.append(f"at: {loc[0]}:{loc[1]}:{loc[2]}")
        if names:
            header.append("assumed: " + ", ".join(names))
        header += [
            "unsat means the obligation holds on every path",
            f"proof_cpp answered: {status} (expecting "
            f"{EXPECT_FOR_STATUS.get(status, EXPECT_UNSAT)} here)",
            "",
        ]
        formulas = [formula for _, formula in (assumptions or [])]
        formulas += [path, z3.Not(condition)]
        name, digest = self._write(
            f"{_slug(owner)}-{_slug(kind)}-{len(self.entries) + 1:04d}", header, formulas
        )
        entry = Entry(
            ident=f"vc-{len(self.entries) + 1:04d}",
            file=name,
            sha256=digest,
            owner=owner,
            symbol=symbol,
            kind=kind,
            message=message,
            status=status,
            expect=EXPECT_FOR_STATUS.get(status, EXPECT_UNSAT),
            assumptions=names,
            file_name=loc[0] if loc else None,
            line=loc[1] if loc else None,
            column=loc[2] if loc else None,
        )
        self.entries.append(entry)
        return entry

    def record_axiom_consistency(self, axioms: list[tuple[str, object]]) -> Entry:
        """公理が矛盾していないかの検査も、同じ形で残す。"""
        names = [label for label, _ in axioms]
        header = [
            "proof_cpp axiom consistency check",
            "assumed: " + ", ".join(names),
            "unsat here means the axioms contradict each other,",
            "which would make every later proof vacuous",
            "",
        ]
        name, digest = self._write("axioms-consistency", header, [f for _, f in axioms])
        entry = Entry(
            ident=f"vc-{len(self.entries) + 1:04d}",
            file=name,
            sha256=digest,
            owner="(axioms)",
            symbol="",
            kind="axiom-consistency",
            message="前提として置いた公理が矛盾していないこと",
            status="proved",
            expect=EXPECT_NOT_UNSAT,
            assumptions=names,
        )
        self.entries.append(entry)
        return entry

    def note_verified(self, symbol: str, proved: int) -> None:
        """すべての検証条件が通った関数を控える。LLVM IR への印に使う。"""
        self.verified[symbol] = proved

    # --- マニフェスト -----------------------------------------------------

    def manifest(self) -> dict:
        proved = sum(1 for e in self.entries if e.status == "proved")
        return {
            "format": FORMAT_VERSION,
            # 道具の版と、前提として置いている言語規則の数。版が違えば
            # encode している規則も違いうるので、どの版が出した証明なのかは
            # 成果物から読めなければならない。
            "tool": f"proof_cpp {__version__}",
            "language_axioms": len(LANGUAGE_AXIOMS),
            "solver": f"z3 {z3.get_version_string()}",
            "source": str(self.source) if self.source else None,
            "source_sha256": (
                sha256_file(self.source) if self.source and self.source.exists() else None
            ),
            "inputs": [
                {"path": path, "sha256": sha256_file(Path(path))}
                for path in sorted(
                    {
                        entry.file_name
                        for entry in self.entries
                        if entry.file_name and Path(entry.file_name).exists()
                    }
                )
            ],
            "specs": [
                {
                    "path": str(path),
                    "sha256": sha256_file(path) if path.exists() else None,
                }
                for path in self.specs
            ],
            "std": self.std,
            "target": self.target,
            "extra_args": self.extra_args,
            "premises": self.axiom_idents,
            "relaxed": self.relaxed,
            "assumptions": self.assumptions,
            "not_verified_functions": self.not_verified,
            "verified_functions": [
                {"symbol": symbol, "proved": count}
                for symbol, count in sorted(self.verified.items())
            ],
            "counts": {
                "total": len(self.entries),
                "proved": proved,
                "other": len(self.entries) - proved,
            },
            "entries": [asdict(e) for e in self.entries],
        }

    def write_manifest(self) -> Path:
        path = self.directory / "manifest.json"
        path.write_text(
            json.dumps(self.manifest(), ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        return path


# --- 再検査 ----------------------------------------------------------------


@dataclass
class RecheckResult:
    entry: dict
    outcome: str  # unsat / sat / unknown / tampered / missing
    ok: bool
    detail: str = ""


def recheck(directory: Path, *, timeout_ms: int = 10000) -> list[RecheckResult]:
    """書き出した証明を読み直し、ソルバへかけ直す。

    記号実行も ClangIR も通さない。ファイルの中身が書き換わっていないことを
    ハッシュで確かめてから、問いだけを解く。
    """
    manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
    results: list[RecheckResult] = []
    for entry in manifest.get("entries", []):
        path = directory / entry["file"]
        if not path.exists():
            results.append(RecheckResult(entry, "missing", False, f"{path} が無い"))
            continue
        text = path.read_text(encoding="utf-8")
        if sha256_text(text) != entry["sha256"]:
            results.append(
                RecheckResult(entry, "tampered", False, "書き出したときと中身が違う")
            )
            continue
        # 目録に書いてある答え（`status`）と、解き直しに期待する答え（`expect`）は
        # 対応している。片方だけ書き換えられていたら、目録が触られている。
        # 問いの中身はハッシュで守られているが、目録の答えは守られていない。
        # `refuted` を `proved` に書き換えるだけで、報告の数え方が変わる。
        declared = entry.get("status")
        stored_expect = entry.get("expect", EXPECT_UNSAT)
        # 公理の無矛盾性のように、`proved` でも `unsat` を期待しない項目が
        # ある（矛盾していないことは「unsat でない」で示す）。そこまで弾くと
        # 正しい成果物が落ちるので、辻褄の合わない組だけを見る。
        inconsistent = (declared == "proved" and stored_expect == EXPECT_SAT) or (
            declared == "refuted" and stored_expect == EXPECT_UNSAT
        )
        if inconsistent:
            results.append(
                RecheckResult(
                    entry,
                    "tampered",
                    False,
                    f"目録の答え `{declared}` と、解き直しに期待する答え"
                    f" `{stored_expect}` が辻褄の合わない組である",
                )
            )
            continue
        # 問いの見出しには、どの関数のどの検査かが書いてある。目録の項目と
        # 食い違っていれば、項目の指す先が差し替えられている。難しい義務に
        # 易しい問いを差すのがいちばん効く改竄なので、ここを突き合わせる。
        lines = text.splitlines()
        leading = []
        for line in lines:
            if not line.startswith(";"):
                break
            leading.append(line)
        head = dict(
            line[2:].split(": ", 1)
            for line in leading
            if line.startswith("; ") and ": " in line
        )
        mismatch = [
            f"{field}（見出し `{head[field]}` ／ 目録 `{entry.get(key)}`）"
            for field, key in (("function", "owner"), ("symbol", "symbol"))
            if field in head and entry.get(key) and head[field] != entry[key]
        ]
        # 目録の見出し（ソース・言語版・緩めた内容）も、問いの側と突き合わせる。
        # 目録だけを書き換えて「別のソースの証明」「緩めていない証明」に見せ
        # かける手は、これで辻褄が合わなくなる。
        for label, value in (
            ("source", str(manifest.get("source", ""))),
            ("std", str(manifest.get("std", ""))),
            (
                "relaxed",
                ", ".join(manifest.get("relaxed") or []) or "なし",
            ),
        ):
            if label in head and head[label] != value:
                mismatch.append(
                    f"{label}（見出し `{head[label]}` ／ 目録 `{value}`）"
                )
        # 何を前提に置いたかも突き合わせる。問いの中身には前提が残るので証明
        # 自体は健全だが、目録から消せば「何に依っているか」の記録が嘘になる。
        in_head = [part for part in head.get("assumed", "").split(", ") if part]
        if sorted(in_head) != sorted(entry.get("assumptions") or []):
            mismatch.append(
                f"前提（見出し {len(in_head)} 件 ／ 目録"
                f" {len(entry.get('assumptions') or [])} 件）"
            )
        if mismatch:
            results.append(
                RecheckResult(
                    entry,
                    "tampered",
                    False,
                    "問いの見出しと目録が食い違っている: " + "、".join(mismatch),
                )
            )
            continue
        solver = z3.Solver()
        solver.set("timeout", timeout_ms)
        solver.add(z3.parse_smt2_file(str(path)))
        outcome = str(solver.check())
        expect = entry.get("expect", EXPECT_UNSAT)
        if expect == EXPECT_ANY:
            # 書き出したときに決めきれなかった問い。解き直して何が返っても、
            # 検証器の答えと食い違ったとは言えない。
            ok = True
        elif expect == EXPECT_NOT_UNSAT:
            ok = outcome != "unsat"
        else:
            ok = outcome == expect
        detail = "" if ok else f"{expect} を期待したが {outcome} だった"
        results.append(RecheckResult(entry, outcome, ok, detail))

    # 目録が指していない問いが残っていないか。項目を消せば、その問いは解き直され
    # ないまま「すべて解き直せた」になる。通らない項目を消すのがいちばん簡単な
    # 改竄なので、置いてあるファイルの側から突き合わせる。
    referenced = {entry.get("file") for entry in manifest.get("entries", [])}
    for path in sorted(directory.glob("*.smt2")):
        if path.name in referenced:
            continue
        results.append(
            RecheckResult(
                {
                    "file": path.name,
                    "ident": "(目録に無い)",
                    "owner": path.name,
                    "symbol": "",
                    "message": "",
                    "status": "orphan",
                },
                "orphan",
                False,
                "この問いを指す項目が目録に無い（項目が消されている）",
            )
        )
    return results


def source_is_current(directory: Path) -> tuple[bool, str]:
    """証明を書いたときのソースが、いまも同じ中身かを確かめる。"""
    manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
    name = manifest.get("source")
    digest = manifest.get("source_sha256")
    if not name or not digest:
        return True, "ソースのハッシュが残っていないので照合しない"
    path = Path(name)
    if not path.exists():
        return True, f"ソース {name} が見つからないので照合しない"
    if sha256_file(path) == digest:
        return True, f"ソース {name} は証明を書いたときと同じ"
    return False, f"ソース {name} は証明を書いたあとに変わっている"


def inputs_are_current(directory: Path) -> list[str]:
    """問いの出どころになったファイルが、証明を書いたときと同じかを見る。

    ソースだけを照合していたので、ヘッダを書き換えても気づけなかった。依存型
    ライブラリのように、証明の中身がヘッダ側にある場合に効かない。
    Only the source was compared, so editing a header went unnoticed -- which
    matters when the substance of the proof lives in a header.
    """
    manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
    notes: list[str] = []
    for item in manifest.get("inputs", []):
        name, digest = item.get("path"), item.get("sha256")
        if not name or not digest:
            continue
        path = Path(name)
        if not path.exists():
            notes.append(f"入力 {name} が見つからないので照合しない")
            continue
        if sha256_file(path) != digest:
            notes.append(f"入力 {name} は証明を書いたあとに変わっている")
    return notes


def specs_are_current(directory: Path) -> list[str]:
    """契約を書いたファイルが、証明を書いたときと同じかを見る。

    証明したのは「このコードがこの契約を満たす」ことである。契約を緩めれば
    同じコードでも通るので、ソースだけ突き合わせても足りない。
    """
    manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
    notes: list[str] = []
    for item in manifest.get("specs") or []:
        path = Path(item["path"])
        if not path.exists():
            notes.append(f"契約 {path} が見つからない")
        elif item.get("sha256") and sha256_file(path) != item["sha256"]:
            notes.append(f"契約 {path} は証明を書いたあとに変わっている")
    return notes


# --- LLVM IR への印 ---------------------------------------------------------

_METADATA_ID_RE = re.compile(r"^!(\d+) = ", re.MULTILINE)
_DEFINE_RE = re.compile(r"^(define\b[^\n]*?)(\s*\{)$", re.MULTILINE)


def annotate_llvm_ir(
    text: str,
    verified: dict[str, int],
    manifest_sha: str,
    silenced: list[str] | None = None,
) -> str:
    """検証を通った関数に、LLVM IR のメタデータとして印を付ける。

    `verified` は マングル名 -> 証明できた検証条件の件数。関数そのものに付けて
    おくと、後段の最適化や別の道具から「この関数は検証済みである」と読める。

    `silenced` は `--ignore-kind` で黙らせた検査の種別。黙らせた分は確かめて
    いないので、印にも残す。残さないと、後段の道具が「全部確かめてある」と
    読んでしまう。
    """
    used = [int(m.group(1)) for m in _METADATA_ID_RE.finditer(text)]
    next_id = max(used) + 1 if used else 0

    nodes: list[str] = []
    per_symbol: dict[str, int] = {}
    for symbol in sorted(verified):
        ident = next_id
        next_id += 1
        ignored = ("!\"ignored: " + ", ".join(silenced) + "\", ") if silenced else ""
        nodes.append(
            f'!{ident} = !{{!"proof_cpp", !"{symbol}", '
            f'i64 {verified[symbol]}, {ignored}!"{manifest_sha}"}}'
        )
        per_symbol[symbol] = ident

    def attach(match: re.Match[str]) -> str:
        head, brace = match.group(1), match.group(2)
        for symbol, ident in per_symbol.items():
            if f"@{symbol}(" in head or f'@"{symbol}"(' in head:
                return f"{head} !proof_cpp.verified !{ident}{brace}"
        return match.group(0)

    out = _DEFINE_RE.sub(attach, text)
    summary_id = next_id
    # 緩めた分は、まとめの節にも残す。関数ごとの節にしか入れていなかったので、
    # 書き出す関数が 1 つも無いときに、緩めたことがどこにも出ていなかった。
    relaxed_note = (', !"ignored: ' + ", ".join(silenced) + '"') if silenced else ""
    nodes.append(
        "!"
        + str(summary_id)
        + ' = !{!"proof_cpp", !"'
        + manifest_sha
        + '", i64 '
        + str(len(per_symbol))
        + relaxed_note
        + "}"
    )
    if not per_symbol:
        headline = (
            "; proof_cpp: 印を付けた関数は無い。"
            + (
                "緩めた分（" + "、".join(silenced) + "）を除くと、"
                "証明できた検証条件が 1 件も無かった。"
                if silenced
                else "証明できた検証条件が 1 件も無かった。"
            )
        )
    elif not silenced:
        headline = "; proof_cpp: 以下の関数は検証を通した。"
    else:
        headline = (
            "; proof_cpp: 以下の関数は、緩めた分（"
            + "、".join(silenced)
            + "）を除いて検証を通した。緩めた分は確かめていない。"
        )
    if not per_symbol:
        headline_en = (
            "; No function is marked: not one verification condition came out"
            + (
                " once what was relaxed (" + ", ".join(silenced) + ") is set aside."
                if silenced
                else "."
            )
        )
    else:
        headline_en = (
            "; The functions listed here were verified;"
            " see the manifest named by the hash."
            if not silenced
            else "; The functions listed here were verified except for what was relaxed ("
            + ", ".join(silenced)
            + "), which was not checked."
        )
    lines = [
        "",
        headline,
        headline_en,
        f"!proof_cpp.verified = !{{{', '.join('!' + str(i) for i in per_symbol.values())}}}"
        if per_symbol
        else "!proof_cpp.verified = !{}",
        f"!proof_cpp.manifest = !{{!{summary_id}}}",
        *nodes,
        "",
    ]
    return out.rstrip("\n") + "\n" + "\n".join(lines)
