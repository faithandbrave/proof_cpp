# proof_cpp をビルドの一部として走らせる。
# Runs proof_cpp as part of the build.
#
# 検証が通らなければビルドが止まるので、証明していないコードが成果物に入らない。
# A failed proof stops the build, so unproved code does not reach the artifact.

# pip install -e . が入れる proof-cpp か、リポジトリ直下の verify を使う。
# Either the proof-cpp that pip install -e . provides, or verify in the
# repository root.
find_program(PROOF_CPP_EXECUTABLE
    NAMES proof-cpp proof_cpp verify
    HINTS ${PROOF_CPP_ROOT}/.venv/bin ${PROOF_CPP_ROOT}
    DOC "proof_cpp の実行ファイル / the proof_cpp executable")

if(NOT PROOF_CPP_EXECUTABLE)
    message(FATAL_ERROR
        "proof_cpp が見つからない。PROOF_CPP_ROOT にリポジトリの場所を渡すこと。\n"
        "proof_cpp was not found; pass PROOF_CPP_ROOT pointing at the repository.")
endif()

# ClangIR 入りの clang。検証にだけ使うので、通常のコンパイラとは別でよい。
# The clang with ClangIR, used only for verification; it need not be the
# compiler the project builds with.
if(NOT PROOF_CPP_CLANG)
    set(PROOF_CPP_CLANG "$ENV{PROOF_CPP_CLANG}")
endif()

# ソース内の契約（pre / post / modifies など）を書くためのヘッダを、
# プロジェクト本体のビルドからも使えるようにする。検証器は検証のときに自分で
# このヘッダを -include するが、普通のコンパイラでビルドするときは、
# プロジェクト側がインクルードパスを通さないと構文エラーになる。
# Makes the header that defines the in-source contract macros available to the
# project's own build. The verifier force-includes it when verifying, but an
# ordinary compiler needs the include path, or the contracts are syntax errors.
if(NOT TARGET proof_cpp::contract)
    add_library(proof_cpp_contract INTERFACE)
    target_include_directories(proof_cpp_contract INTERFACE ${PROOF_CPP_ROOT}/include)
    add_library(proof_cpp::contract ALIAS proof_cpp_contract)
endif()

# proof_cpp_verify(<target> SOURCES <src>...
#                  [ALL] [STD <std>] [INCLUDES <dir>...] [SPECS <file>...]
#                  [ARGS <arg>...])
#
#   ALL      契約の無い関数も未定義動作だけ検査する
#            Check undefined behaviour even in functions without contracts
#   STD      言語バージョン（既定はターゲットの CXX_STANDARD）
#            The language version; defaults to the target's CXX_STANDARD
#   INCLUDES ターゲットのプロパティに出てこないインクルードパス
#            Include paths not reachable from the target's properties
#   HEADERS  契約を書いたヘッダ。直したときに検証し直すために挙げる
#            Headers that carry contracts, listed so that editing one re-runs
#            the proof
#   SPECS    追加で読む契約ファイル。呼び出し先がほかの翻訳単位にあるとき、
#            その `.proof` をここに並べると、呼び出し側の検証でも契約が使われる
#            Extra contract files. When a callee lives in another translation
#            unit, listing its `.proof` here lets the caller use its contract
#   ARGS     検証器へそのまま渡す引数（--timeout など）
#            Arguments passed straight through (--timeout and such)
#
# 各ソースを検証し、すべて通ってからターゲットをビルドする。
# Verifies each source, and the target is built only once all of them pass.
function(proof_cpp_verify target)
    cmake_parse_arguments(PV "ALL" "STD" "SOURCES;ARGS;INCLUDES;SPECS;HEADERS" ${ARGN})
    if(NOT PV_STD)
        set(PV_STD cxx_std_17)
        get_target_property(_std ${target} CXX_STANDARD)
        if(_std)
            set(PV_STD "c++${_std}")
        else()
            set(PV_STD "c++17")
        endif()
    endif()

    # 検証にもインクルードパスが要る。ターゲットに設定したものを構成時に読み、
    # 足りなければ INCLUDES で足す。-X は 1 つにつき 1 回渡す。
    # Verification needs the include paths too. Those set on the target are read
    # at configure time; INCLUDES adds more. -X is passed once per path.
    set(_inc_args "")
    get_target_property(_target_incs ${target} INCLUDE_DIRECTORIES)
    if(_target_incs)
        list(APPEND PV_INCLUDES ${_target_incs})
    endif()
    # リンクしているターゲットから継承するパスも要る。PUBLIC で公開された
    # インクルードディレクトリは、ここにしか出てこない。
    # Paths inherited from linked targets are needed too: a directory exposed
    # with PUBLIC appears only here.
    get_target_property(_linked ${target} LINK_LIBRARIES)
    if(_linked)
        foreach(_dep ${_linked})
            if(TARGET ${_dep})
                get_target_property(_dep_incs ${_dep} INTERFACE_INCLUDE_DIRECTORIES)
                if(_dep_incs)
                    list(APPEND PV_INCLUDES ${_dep_incs})
                endif()
            endif()
        endforeach()
    endif()
    list(REMOVE_DUPLICATES PV_INCLUDES)
    foreach(_inc ${PV_INCLUDES})
        # インストールできるライブラリは、インクルードディレクトリを
        # `$<BUILD_INTERFACE:...>` で包むのが普通である。構成時には展開され
        # ないので、ここで中身を取り出す。取り出せないジェネレータ式は、黙って
        # 捨てずに知らせる。
        # An installable library normally wraps its include directory in
        # `$<BUILD_INTERFACE:...>`, which is not expanded at configure time, so
        # unwrap it here. A generator expression that cannot be unwrapped is
        # reported rather than dropped in silence.
        if(_inc MATCHES "^\\$<BUILD_INTERFACE:(.+)>$")
            list(APPEND _inc_args "-X=-I${CMAKE_MATCH_1}")
        elseif(_inc MATCHES "^\\$<INSTALL_INTERFACE:")
            # インストール後のパス。ビルド中には存在しないので使わない。
        elseif(_inc MATCHES "^\\$<")
            message(WARNING
                "proof_cpp: ジェネレータ式のインクルードパスは渡せない: ${_inc}。"
                "INCLUDES で直に渡すこと / pass it through INCLUDES instead")
        else()
            list(APPEND _inc_args "-X=-I${_inc}")
        endif()
    endforeach()

    set(_spec_args "")
    foreach(_spec ${PV_SPECS})
        get_filename_component(_spec_abs ${_spec} ABSOLUTE)
        list(APPEND _spec_args -s ${_spec_abs})
    endforeach()

    set(_stamps "")
    foreach(_src ${PV_SOURCES})
        get_filename_component(_abs ${_src} ABSOLUTE)
        get_filename_component(_name ${_src} NAME_WE)
        set(_stamp ${CMAKE_CURRENT_BINARY_DIR}/proof/${_name}.verified)
        # ヘッダに契約を書く構成では、ヘッダを直しても検証し直されないと
        # 意味がない。HEADERS に挙げたものを依存に加える（CMake は検証の
        # コマンドが何を include するかを知らないので、ここは手で挙げる）。
        # With contracts in headers, editing one has to re-run the proof, so
        # whatever HEADERS lists becomes a dependency. CMake cannot know what
        # the verification command includes, so the list is written by hand.
        set(_depends ${_abs})
        # 同名の契約ファイルがあれば、それが変わったときも検証し直す。
        # A contract file of the same name is a dependency too.
        string(REGEX REPLACE "\\.[^.]+$" ".proof" _proof ${_abs})
        if(EXISTS ${_proof})
            list(APPEND _depends ${_proof})
        endif()

        set(_cmd ${PROOF_CPP_EXECUTABLE} ${_abs} --std ${PV_STD})
        if(PROOF_CPP_CLANG)
            list(APPEND _cmd --clang ${PROOF_CPP_CLANG})
        endif()
        if(PV_ALL)
            list(APPEND _cmd --all)
        endif()
        list(APPEND _cmd ${_inc_args} ${_spec_args} ${PV_ARGS})
        list(APPEND _depends ${PV_SPECS} ${PV_HEADERS})

        add_custom_command(
            OUTPUT ${_stamp}
            COMMAND ${CMAKE_COMMAND} -E make_directory ${CMAKE_CURRENT_BINARY_DIR}/proof
            COMMAND ${_cmd}
            COMMAND ${CMAKE_COMMAND} -E touch ${_stamp}
            DEPENDS ${_depends}
            COMMENT "証明中 / proving ${_src}"
            VERBATIM)
        list(APPEND _stamps ${_stamp})
    endforeach()

    add_custom_target(${target}_proof DEPENDS ${_stamps})
    add_dependencies(${target} ${target}_proof)
endfunction()
