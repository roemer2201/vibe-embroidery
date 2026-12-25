#!/usr/bin/env bash
#
# build-package.sh
#
# Description:
#   Builds the Linux packages of Vibe Embroidery: a tar archive that runs from
#   any directory, and a deb package for Ubuntu. Both contain the same bundle
#   of program, Python, Qt and all other libraries, made by PyInstaller.
#
#   All results and temporary files stay below the output directory and the
#   directory "build" of the project; both are ignored by git.
#
# Program flow:
#   1. Set defaults, load packaging/packaging.conf, apply environment
#      variables, parse the command line (in this order of precedence).
#   2. Determine the version and check that all needed tools are present.
#   3. Create a Python environment with exactly the versions in uv.lock.
#   4. Collect the license texts and let PyInstaller create the bundle.
#   5. Try the bundle: create files, open the window without a screen, look for
#      its log.
#   6. Pack the bundle as tar archive and as deb, check the deb with lintian.
#   7. If requested: install, try and remove the deb in a clean container of
#      every target system.
#   8. Print the list of produced files.
#
# Usage:
#   build-package.sh [-v|--verbose] [-s|--silent] [-f|--formats LIST]
#                    [-o|--output DIR] [--reuse-bundle] [--no-lint]
#                    [--test|--no-test] [-e|--engine ENGINE]
#
# Version: 1.1.0  (2026-12-25)
#
# Configuration file: unlike the organisation based lookup of the general
# script conventions, the configuration lives in the project
# (packaging/packaging.conf), because it describes this project's packages
# and is versioned with it.

set -euo pipefail

SCRIPT_NAME="$(basename -- "${0}")"
SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
# The script lives in packaging/ of the project.
PROJECT_ROOT="$(cd -- "${SCRIPT_DIR}/.." && pwd)"

# --- Built-in defaults (lowest precedence) --------------------------------
PKG_NAME="vibe-embroidery"
PKG_FORMATS="tar deb"
PKG_DEB_TARGETS="ubuntu:24.04"
PKG_LINT="yes"
PKG_INSTALL_TEST="none"
PKG_CONTAINER_ENGINE="docker"
PKG_CONTAINER_OPTS=""
PKG_SMOKE_TEST="true"
PKG_OUTPUT_DIR="${PROJECT_ROOT}/packaging/out"

# --- Configuration file -----------------------------------------------------
CONFIG_FILE="${BUILD_PACKAGE_CONFIG:-${PROJECT_ROOT}/packaging/packaging.conf}"
if [ -f "${CONFIG_FILE}" ]; then
    # shellcheck source=packaging/packaging.conf
    . "${CONFIG_FILE}"
fi

# --- Environment variables (override the configuration file) ---------------
FORMATS="${BUILD_PACKAGE_FORMATS-${PKG_FORMATS}}"
DEB_TARGETS="${BUILD_PACKAGE_DEB_TARGETS-${PKG_DEB_TARGETS}}"
OUTPUT_DIR="${BUILD_PACKAGE_OUTPUT-${PKG_OUTPUT_DIR}}"
LINT="${BUILD_PACKAGE_LINT-${PKG_LINT}}"
INSTALL_TEST="${BUILD_PACKAGE_TEST-${PKG_INSTALL_TEST}}"
ENGINE="${BUILD_PACKAGE_ENGINE-${PKG_CONTAINER_ENGINE}}"
CONTAINER_OPTS="${BUILD_PACKAGE_CONTAINER_OPTS-${PKG_CONTAINER_OPTS}}"
SMOKE_TEST="${BUILD_PACKAGE_SMOKE_TEST-${PKG_SMOKE_TEST}}"
REUSE_BUNDLE="${BUILD_PACKAGE_REUSE_BUNDLE:-0}"
VERBOSE="${BUILD_PACKAGE_VERBOSE:-0}"
SILENT="${BUILD_PACKAGE_SILENT:-0}"

# Print usage information.
usage() {
    cat <<'USAGE'
Usage: build-package.sh [OPTIONS]

Builds the Linux packages of Vibe Embroidery.

Options:
  -f, --formats LIST   Formats to build, space separated: tar deb
                       Env: BUILD_PACKAGE_FORMATS      Conf: PKG_FORMATS
  -o, --output DIR     Directory for the packages.
                       Env: BUILD_PACKAGE_OUTPUT       Conf: PKG_OUTPUT_DIR
                       Default: packaging/out
      --deb-targets LIST
                       Container images for --test, space separated.
                       Env: BUILD_PACKAGE_DEB_TARGETS  Conf: PKG_DEB_TARGETS
      --reuse-bundle   Pack the bundle of the last run again (steps 3 to 5
                       are left out).
                       Env: BUILD_PACKAGE_REUSE_BUNDLE Default: 0
      --no-lint        Do not check the deb with lintian.
                       Env: BUILD_PACKAGE_LINT=no      Conf: PKG_LINT
      --test           Install and try the deb in a clean container.
      --no-test        Do not.
                       Env: BUILD_PACKAGE_TEST=container|none
                                                       Conf: PKG_INSTALL_TEST
  -e, --engine ENGINE  Container engine: docker or podman.
                       Env: BUILD_PACKAGE_ENGINE       Conf: PKG_CONTAINER_ENGINE
      --container-opts OPTS
                       Extra options for creating the container.
                       Env: BUILD_PACKAGE_CONTAINER_OPTS
                                                       Conf: PKG_CONTAINER_OPTS
  -v, --verbose        Show the output of all tools.
                       Env: BUILD_PACKAGE_VERBOSE      Default: 0
  -s, --silent         Only show errors.
                       Env: BUILD_PACKAGE_SILENT       Default: 0
  -h, --help           Show this help and exit.

The commands of the installation test can only be changed in the
configuration (PKG_SMOKE_TEST) or by the variable BUILD_PACKAGE_SMOKE_TEST.

Precedence for every option: command line > environment variable >
packaging/packaging.conf (or the file in BUILD_PACKAGE_CONFIG) > built-in
default.

Needed tools: uv (https://docs.astral.sh/uv/) for the bundle; the packages
debhelper, dpkg-dev, build-essential and lintian for the deb.

Examples:
  packaging/build-package.sh
  packaging/build-package.sh --formats deb --reuse-bundle --test
USAGE
}

# --- Output -----------------------------------------------------------------
# Console output only. TODO(logging): add logger/syslog output only after
# asking the user how logging should look (script-conventions memory
# "logging-deferred").
say() {
    if [ "${SILENT}" -ne 1 ]; then
        printf '%s\n' "$*"
    fi
}
debug() {
    if [ "${VERBOSE}" -eq 1 ]; then
        printf 'debug: %s\n' "$*"
    fi
}
die() {
    printf '%s: error: %s\n' "${SCRIPT_NAME}" "$*" >&2
    exit 1
}

# Runs a command and shows its output only in verbose mode or after a failure.
# Build tools report ordinary progress on stderr, so both streams are kept.
run() {
    local log rc=0
    if [ "${VERBOSE}" -eq 1 ]; then
        "$@"
        return
    fi
    log="$(mktemp)"
    "$@" > "${log}" 2>&1 || rc=$?
    if [ "${rc}" -ne 0 ]; then
        cat -- "${log}" >&2
    fi
    rm -f -- "${log}"
    return "${rc}"
}

# --- Argument parsing (highest precedence) --------------------------------
need_arg() {
    if [ "${2}" -lt 2 ]; then
        printf '%s: option %s requires an argument\n' "${SCRIPT_NAME}" "${1}" >&2
        exit 2
    fi
}
while [ "$#" -gt 0 ]; do
    case "${1}" in
        -f|--formats)     need_arg "${1}" "$#"; FORMATS="${2}"; shift 2 ;;
        -o|--output)      need_arg "${1}" "$#"; OUTPUT_DIR="${2}"; shift 2 ;;
        --deb-targets)    need_arg "${1}" "$#"; DEB_TARGETS="${2}"; shift 2 ;;
        --reuse-bundle)   REUSE_BUNDLE=1; shift ;;
        --no-lint)        LINT="no"; shift ;;
        --test)           INSTALL_TEST="container"; shift ;;
        --no-test)        INSTALL_TEST="none"; shift ;;
        -e|--engine)      need_arg "${1}" "$#"; ENGINE="${2}"; shift 2 ;;
        --container-opts) need_arg "${1}" "$#"; CONTAINER_OPTS="${2}"; shift 2 ;;
        -v|--verbose)     VERBOSE=1; shift ;;
        -s|--silent)      SILENT=1; shift ;;
        -h|--help)        usage; exit 0 ;;
        *)
            printf '%s: unknown argument: %s\n' "${SCRIPT_NAME}" "${1}" >&2
            usage >&2
            exit 2
            ;;
    esac
done

if [ "${SILENT}" = 1 ] && [ "${VERBOSE}" = 1 ]; then
    printf '%s: --silent and --verbose are mutually exclusive\n' "${SCRIPT_NAME}" >&2
    exit 2
fi

VERSION=""
ARCH="$(uname -m)"
BUNDLE="${PROJECT_ROOT}/build/dist/${PKG_NAME}"
WORK_DIR=""
DEB_FILE=""
PRODUCED=()

# --- Checks -------------------------------------------------------------------
require_tool() {
    command -v "${1}" > /dev/null 2>&1 || die "required tool not found: ${1} (${2})"
}

# True if a format was selected.
wants() {
    [[ " ${FORMATS} " == *" ${1} "* ]]
}

# Validate all settings before anything is created.
check_prerequisites() {
    local format changelog missing
    # The name becomes part of paths and of commands in the test container.
    [[ "${PKG_NAME}" =~ ^[a-z0-9][a-z0-9+.-]*$ ]] || die "invalid package name: ${PKG_NAME}"
    [ -n "${FORMATS// /}" ] || die "no formats selected"
    for format in ${FORMATS}; do
        case "${format}" in tar|deb) ;; *) die "unknown format: ${format}" ;; esac
    done
    case "${LINT}" in yes|no) ;; *) die "lint must be yes or no, not: ${LINT}" ;; esac
    case "${INSTALL_TEST}" in none|container) ;; *) die "unknown test: ${INSTALL_TEST}" ;; esac
    case "${REUSE_BUNDLE}:${SILENT}:${VERBOSE}" in
        [01]:[01]:[01]) ;;
        *) die "reuse-bundle, silent and verbose must be 0 or 1" ;;
    esac
    [ -n "${OUTPUT_DIR}" ] || die "the output directory must not be empty"
    OUTPUT_DIR="$(realpath -m -- "${OUTPUT_DIR}")"
    WORK_DIR="${OUTPUT_DIR}/work"

    # The version has a single source, the Python package.
    VERSION="$(sed -n 's/^__version__ = "\(.*\)"$/\1/p' \
        "${PROJECT_ROOT}/src/vibe_embroidery/__init__.py")"
    [[ "${VERSION}" =~ ^[0-9][0-9A-Za-z.+~]*$ ]] || die "unusable version: ${VERSION:-none}"

    if [ "${REUSE_BUNDLE}" -eq 1 ]; then
        [ -x "${BUNDLE}/${PKG_NAME}" ] || die "there is no bundle in ${BUNDLE}"
    else
        require_tool uv "https://docs.astral.sh/uv/"
    fi
    if wants deb; then
        require_tool dpkg-buildpackage "package dpkg-dev"
        require_tool dh "package debhelper"
        if [ "${LINT}" = "yes" ]; then
            require_tool lintian "or use --no-lint"
        fi
        # Fail now and not after the bundle has been built.
        if ! missing="$(cd -- "${PROJECT_ROOT}" && LC_ALL=C dpkg-checkbuilddeps 2>&1)"; then
            die "packages are missing: ${missing##*: }"
        fi
        # The changelog is documentation for people. It is checked here, but
        # never written by this script.
        changelog="$(sed -n '1s/^[^(]*(\([^)]*\)).*/\1/p' "${PROJECT_ROOT}/debian/changelog")"
        [ "${changelog}" = "${VERSION}" ] \
            || die "debian/changelog has version ${changelog}, the program ${VERSION}; use dch -v"
    fi
    if [ "${INSTALL_TEST}" = "container" ]; then
        wants deb || die "--test needs the format deb"
        case "${ENGINE}" in docker|podman) ;; *) die "unknown container engine: ${ENGINE}" ;; esac
        require_tool "${ENGINE}" "container engine"
        [ -n "${DEB_TARGETS// /}" ] || die "--test needs a target in PKG_DEB_TARGETS"
    fi
    debug "version ${VERSION}, formats: ${FORMATS}, output: ${OUTPUT_DIR}"
}

# --- Bundle -------------------------------------------------------------------
# The environment is separate from the one used for development. "--frozen"
# takes exactly the versions of uv.lock, so every build has the same content.
build_bundle() {
    say "bundle: preparing the Python environment"
    export UV_PROJECT_ENVIRONMENT="${WORK_DIR}/venv"
    export UV_PYTHON="3.12"
    # Always the same Python, no matter what the build host offers.
    export UV_PYTHON_PREFERENCE="only-managed"
    run uv sync --project "${PROJECT_ROOT}" --frozen --no-dev --group build
    local python="${WORK_DIR}/venv/bin/python"

    say "bundle: collecting license texts"
    run "${python}" "${PROJECT_ROOT}/packaging/collect_licenses.py"

    say "bundle: running PyInstaller"
    rm -rf -- "${BUNDLE}"
    run "${python}" -m PyInstaller "${PROJECT_ROOT}/packaging/${PKG_NAME}.spec" \
        --noconfirm --clean --log-level WARN \
        --distpath "${PROJECT_ROOT}/build/dist" --workpath "${PROJECT_ROOT}/build/work"
}

# A bundle may lack modules that are only missed at run time. Therefore both
# programs have to do real work, with settings that do not touch the user's.
try_bundle() {
    local place="${WORK_DIR}/try"
    say "bundle: trying the programs"
    rm -rf -- "${place}"
    mkdir -p -- "${place}/config"
    export VIBE_EMBROIDERY_CONFIG_DIR="${place}/config"
    run "${BUNDLE}/${PKG_NAME}-cli" monogram ABC \
        "${place}/a.jef" "${place}/a.dst" "${place}/a.vemb" "${place}/a.png" "${place}/a.pdf"
    run "${BUNDLE}/${PKG_NAME}-cli" check "${place}/a.jef"
    QT_QPA_PLATFORM=offscreen run "${BUNDLE}/${PKG_NAME}" --self-test "${place}/window.png"
    [ -s "${place}/window.png" ] || die "the graphical program did not open its window"
    grep -q "end, status 0" "${place}"/config/logs/*.log ||
        die "the graphical program did not write its log"
    unset VIBE_EMBROIDERY_CONFIG_DIR
}

# --- tar ----------------------------------------------------------------------
build_tar() {
    local name="${PKG_NAME}-${VERSION}-linux-${ARCH}"
    say "tar: packing ${name}.tar.gz"
    # The transformation renames the top directory, but leaves links alone.
    tar -C "${BUNDLE}/.." --owner=0 --group=0 --sort=name \
        --transform "flags=r;s,^${PKG_NAME},${name}," \
        -czf "${OUTPUT_DIR}/${name}.tar.gz" "${PKG_NAME}"
    PRODUCED+=("${OUTPUT_DIR}/${name}.tar.gz")
}

# --- deb ----------------------------------------------------------------------
# Built in a copy, because debhelper leaves files in the source directory and
# puts the package next to it. The bundle is linked instead of copied.
build_deb() {
    local copy="${WORK_DIR}/deb/${PKG_NAME}-${VERSION}"
    local files=()
    say "deb: building with debhelper"
    rm -rf -- "${WORK_DIR}/deb"
    mkdir -p -- "${copy}/build/dist"
    cp -a -- "${PROJECT_ROOT}/debian" "${copy}/"
    (cd -- "${PROJECT_ROOT}" && cp -a --parents -- packaging/linux src/vibe_embroidery/ui/data \
        "${copy}/")
    cp -al -- "${BUNDLE}" "${copy}/build/dist/" 2> /dev/null \
        || cp -a -- "${BUNDLE}" "${copy}/build/dist/"
    (cd -- "${copy}" && run dpkg-buildpackage -us -uc -b)

    files=("${WORK_DIR}/deb/${PKG_NAME}"_*.deb)
    [ -e "${files[0]}" ] || die "dpkg-buildpackage produced no package"
    DEB_FILE="${OUTPUT_DIR}/$(basename -- "${files[0]}")"
    cp -- "${files[0]}" "${DEB_FILE}"
    PRODUCED+=("${DEB_FILE}")
    if [ "${LINT}" = "yes" ]; then
        say "deb: checking with lintian"
        # The distribution "unstable" in the changelog is meant for Debian.
        lintian --suppress-tags bad-distribution-in-changes-file --fail-on error \
            "${DEB_FILE}" >&2 || die "lintian reported errors"
    fi
}

# Install, try and remove the package in a container without any leftovers of
# the build host. "cp" instead of a bind mount avoids files owned by root.
test_deb() (
    local target="${1}" name="build-package-$$" opts=() proxy=() var
    say "deb: installation test on ${target}"
    read -r -a opts <<< "${CONTAINER_OPTS}"
    for var in http_proxy https_proxy no_proxy HTTP_PROXY HTTPS_PROXY NO_PROXY; do
        if [ -n "${!var:-}" ]; then
            proxy+=(-e "${var}=${!var}")
        fi
    done
    trap '"${ENGINE}" rm -f "${name}" > /dev/null 2>&1 || :' EXIT
    run "${ENGINE}" create --name "${name}" "${proxy[@]}" "${opts[@]}" \
        --entrypoint /bin/sh "${target}" -c "
            set -e
            export DEBIAN_FRONTEND=noninteractive
            apt-get update -qq
            apt-get install -y -qq --no-install-recommends /${PKG_NAME}.deb
            ${SMOKE_TEST}
            apt-get purge -y -qq ${PKG_NAME}
            if [ -e /usr/lib/${PKG_NAME} ] || [ -e /usr/bin/${PKG_NAME} ]; then
                echo 'files are left after removing the package' >&2
                exit 1
            fi
        "
    run "${ENGINE}" cp "${DEB_FILE}" "${name}:/${PKG_NAME}.deb"
    run "${ENGINE}" start -a "${name}"
)

# --- Main ---------------------------------------------------------------------
main() {
    check_prerequisites
    mkdir -p -- "${WORK_DIR}"
    if [ "${REUSE_BUNDLE}" -eq 0 ]; then
        build_bundle
        try_bundle
    fi
    if wants tar; then
        build_tar
    fi
    if wants deb; then
        build_deb
        if [ "${INSTALL_TEST}" = "container" ]; then
            local target
            for target in ${DEB_TARGETS}; do
                test_deb "${target}"
            done
        fi
    fi
    say "finished:"
    local file
    for file in "${PRODUCED[@]}"; do
        say "  ${file} ($(du -h -- "${file}" | cut -f 1))"
    done
}

main
