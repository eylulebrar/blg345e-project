#!/bin/sh
# BLG 345E Term Project, Phase 2 -- build script
#
# The checker is written in Python 3 (standard library only), so "building"
# means checking the interpreter, byte-compiling the sources and making the
# my_checker launcher executable.
#
#   ./build.sh            build (same as: ./build.sh build)
#   ./build.sh test       run all 18 properties and compare with the expected verdicts
#   ./build.sh compare    differential validation against NuSMV (needs NuSMV on PATH)
#   ./build.sh report     compile report/phase2_report.pdf (needs latexmk + pdflatex)
#   ./build.sh zip        build Project_Phase2_Team02.zip from the last git commit
#   ./build.sh clean      remove generated files
#
# Run it from the project root:  sh build.sh test

set -e
cd "$(dirname "$0")"

PYTHON="${PYTHON:-python3}"
TEAM="${TEAM:-02}"
ZIP="Project_Phase2_Team${TEAM}.zip"

# property id : model name : expected verdict
PROPERTIES="
DP1:philosophers:SATISFIED DP2:philosophers:SATISFIED
DP3:philosophers:SATISFIED DP4:philosophers:VIOLATED
PET1:peterson:SATISFIED PET2:peterson:VIOLATED
PET3:peterson:VIOLATED PET4:peterson:VIOLATED
ABP1:abp:VIOLATED ABP2:abp:SATISFIED
RW1:railway:VIOLATED RW2:railway:VIOLATED RW3:railway:SATISFIED
EL1:elevator:SATISFIED EL2:elevator:VIOLATED EL3:elevator:SATISFIED
custom_prop1:elevator:SATISFIED custom_prop2:railway:VIOLATED
"

build() {
    "$PYTHON" -c 'import sys; assert sys.version_info >= (3, 6), "Python 3.6+ required"'
    "$PYTHON" -m py_compile src/checker.py
    chmod +x my_checker
    echo "Build OK: run ./my_checker --parse <model.json> or ./my_checker --check <model.json> <property.json>"
}

run_tests() {
    build
    fail=0
    for entry in $PROPERTIES; do
        id=${entry%%:*}; rest=${entry#*:}; model=${rest%%:*}; expected=${rest#*:}
        got=$(./my_checker --check "models/$model.json" "properties/$id.json" | sed -n 's/^\[RESULT\]: //p')
        if [ "$got" = "$expected" ]; then
            printf '  PASS  %-13s %s\n' "$id" "$got"
        else
            printf '  FAIL  %-13s expected %s, got %s\n' "$id" "$expected" "$got"
            fail=1
        fi
    done
    return $fail
}

case "${1:-build}" in
    build)   build ;;
    test)    run_tests ;;
    compare) build; "$PYTHON" scripts/compare_ltl.py ;;
    report)  cd report && latexmk -pdf -interaction=nonstopmode phase2_report.tex ;;
    zip)     rm -f "$ZIP"
             git archive --format=zip --prefix="Project_Phase2_Team${TEAM}/" -o "$ZIP" HEAD
             echo "Created $ZIP from the last commit (uncommitted changes are not included)." ;;
    clean)   rm -rf src/__pycache__ scripts/__pycache__ "$ZIP"
             (cd report && latexmk -c >/dev/null 2>&1) || true ;;
    *)       echo "usage: sh build.sh [build|test|compare|report|zip|clean]" >&2; exit 2 ;;
esac
