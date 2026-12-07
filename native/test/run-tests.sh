#!/usr/bin/env bash
# PC tests of the run logic (native/src/anducal/core) with a simulated light and camera.
# Compiles core (Java 8 API, no Android) and the tests with JDK 17 and runs them.
# Usage: native/test/run-tests.sh [json|runfile|header|plan|hs|run|special ...]
set -euo pipefail

HERE=$(cd "$(dirname "$0")" && pwd)
ROOT=$(cd "$HERE/../.." && pwd)
JAVA_HOME=${JAVA_HOME_17:-/usr/lib/jvm/java-17-openjdk}
# a directory per run (parallel runs must not delete each other's files); kept when a test fails
B=$ROOT/native/build/test-$$
rm -rf "$B"
mkdir -p "$B/classes"

# core alone first: --release 8 checks that only the Java 8 API is used (and nothing from android.*)
"$JAVA_HOME/bin/javac" --release 8 -Xlint:all -Werror -encoding UTF-8 -d "$B/classes" \
    $(find "$ROOT/native/src/anducal/core" -name '*.java')
"$JAVA_HOME/bin/javac" --release 8 -Xlint:all,-options -encoding UTF-8 -cp "$B/classes" -d "$B/classes" \
    $(find "$HERE" -name '*.java')

if "$JAVA_HOME/bin/java" -ea -cp "$B/classes" -Druns="$ROOT/runs" -Dfixtures="$HERE/fixtures" ${JAVA_TEST_OPTS:-} \
        -Dout="$B/out" anducal.test.Tests "$@"; then
    [ -n "${KEEP_TEST_OUT:-}" ] || rm -rf "$B"
else
    echo "test output kept in $B" >&2
    exit 1
fi
