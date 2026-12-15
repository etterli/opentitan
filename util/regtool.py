#!/usr/bin/env python3
# Copyright lowRISC contributors (OpenTitan project).
# Licensed under the Apache License, Version 2.0, see LICENSE for details.
# SPDX-License-Identifier: Apache-2.0
r"""Command-line tool to validate and convert register hjson

"""
import argparse
import logging as log
import re
import sys
from pathlib import Path
from typing import List, Optional, Tuple

from reggen import (
    gen_cfg_md, gen_cheader, gen_dv, gen_fpv, gen_md, gen_html, gen_json, gen_lint_top, gen_rtl,
    gen_rust, gen_sec_cm_testplan, gen_selfdoc, systemrdl_exporter, gen_tock, version,
    vendor_specific
)
from reggen.ip_block import IpBlock

import version_file

DESC = """regtool, generate register info from Hjson source

The directory formats (-r, -s, -f, --sec-cm-testplan, --lint-top) can be
combined in one call. Each output goes to the directory given with its
--outdir-<format> option or to its default directory."""

USAGE = '''
  regtool [options]
  regtool [options] <input>
  regtool (-h | --help)
  regtool (-V | --version)
'''


def parse_block(args: argparse.Namespace,
                params: List[Tuple[str, str]]) -> Tuple[str, IpBlock]:
    """Read the input and parse it, return the source text and the IpBlock."""
    srcfull = args.input.read()

    try:
        obj = IpBlock.from_text(srcfull, params, args.input.name, args.node)
    except ValueError as err:
        log.error(str(err))
        sys.exit(1)

    # Parse and validate alias register definitions (this ensures that the
    # structure of the original register node and the alias register file is
    # identical).
    if args.alias is not None:
        try:
            obj.alias_from_path(args.scrub, args.alias)
        except ValueError as err:
            log.error(str(err))
            sys.exit(1)
    else:
        if args.scrub:
            raise ValueError('The --scrub argument is only meaningful in '
                             'combination with the --alias argument')

    return srcfull, obj


def gen_to_outfile(args: argparse.Namespace, fmt: str,
                   params: List[Tuple[str, str]]) -> Optional[int]:
    """Generate a format that writes a single file (stdout by default)."""
    if args.outdir is not None:
        log.error('The {} format expects an output file, '
                  'not an output directory.'.format(fmt))
        sys.exit(1)

    outfile = args.outfile

    # Extract version stamp from file
    version_stamp = version_file.VersionInformation(args.version_stamp)

    if fmt == 'doc':
        with outfile:
            gen_selfdoc.document(outfile)
        sys.exit(0)

    srcfull, obj = parse_block(args, params)

    if args.novalidate:
        with outfile:
            gen_json.gen_json(obj, outfile, fmt)
            outfile.write('\n')
        return None

    src_lic = None
    src_copy = ''
    found_spdx = None
    found_lunder = None
    copy = re.compile(r'.*(copyright.*)|(.*\(c\).*)', re.IGNORECASE)
    # REUSE-IgnoreStart
    spdx = re.compile(r'.*(SPDX-License-Identifier:.+)')
    # REUSE-IgnoreEnd
    lunder = re.compile(r'.*(Licensed under.+)', re.IGNORECASE)
    for line in srcfull.splitlines():
        mat = copy.match(line)
        if mat is not None:
            src_copy += mat.group(1)
        mat = spdx.match(line)
        if mat is not None:
            found_spdx = mat.group(1)
        mat = lunder.match(line)
        if mat is not None:
            found_lunder = mat.group(1)
    if found_lunder:
        src_lic = found_lunder
    if found_spdx:
        src_lic = found_spdx if src_lic is None else src_lic + '\n' + found_spdx

    with outfile:
        if fmt == 'registers':
            return gen_md.gen_md(obj, outfile)
        elif fmt == 'interfaces':
            # Assumes the registers will be in a file called `registers.md`
            # and within the same location as the output's destination.
            # Exposing this as an option would nice to do.
            gen_cfg_md.gen_cfg_md(obj, outfile, "registers.md")
            return None
        elif fmt == 'doc_html_old':
            return gen_html.gen_html(obj, outfile)
        elif fmt == 'cdh':
            return gen_cheader.gen_cdefines(obj, outfile, src_lic,
                                            src_copy)
        elif fmt == 'rs':
            return gen_rust.gen_rust(obj, outfile, src_lic, src_copy)
        elif fmt == 'trs':
            return gen_tock.gen_tock(obj, outfile, args.input.name, src_lic,
                                     src_copy, version_stamp)
        elif fmt == 'systemrdl':
            return systemrdl_exporter.SystemrdlExporter(obj).export(outfile)
        else:
            gen_json.gen_json(obj, outfile, fmt)
            return None


def gen_to_outdirs(args: argparse.Namespace, formats: List[Tuple[str, str]],
                   params: List[Tuple[str, str]]) -> int:
    """Generate formats that write to an output directory, each to its own."""
    infile = args.input
    names = ', '.join(fmt for fmt, _ in formats)
    if args.outfile is not sys.stdout:
        log.error('The directory formats ({}) write to an output directory, '
                  'not to an output file.'.format(names))
        sys.exit(1)

    outdirs = {}
    for fmt, dirspec in formats:
        fmt_outdir = getattr(args, 'outdir_' + fmt)
        if args.outdir is not None:
            outdirs[fmt] = args.outdir
        elif fmt_outdir is not None:
            outdirs[fmt] = fmt_outdir
        elif infile is not sys.stdin:
            outdirs[fmt] = str(Path(infile.name).parents[1].joinpath(dirspec))
        else:
            # We're using sys.stdin, so can't infer an output directory name.
            # --outdir is only accepted for a single format.
            opts = '--outdir-' + fmt.replace('_', '-')
            if len(formats) == 1:
                opts = '--outdir or ' + opts
            log.error(
                'The {} format writes to an output directory, which '
                'cannot be inferred automatically if the input comes '
                'from stdin. Use {} to specify it manually.'.format(fmt, opts))
            sys.exit(1)

    _, obj = parse_block(args, params)

    for fmt, outdir in outdirs.items():
        if fmt == 'rtl':
            rc = gen_rtl.gen_rtl(obj, outdir)
        elif fmt == 'sec_cm_testplan':
            rc = gen_sec_cm_testplan.gen_sec_cm_testplan(obj, outdir)
        elif fmt == 'lint_top':
            rc = gen_lint_top.gen_lint_top(obj, outdir)
        elif fmt == 'dv':
            rc = gen_dv.gen_dv(obj, args.dv_base_names, outdir)
        elif fmt == 'fpv':
            rc = gen_fpv.gen_fpv(obj, outdir)
        else:
            raise ValueError('No generator for the {} format.'.format(fmt))
        # Stop at the first failing format, the remaining ones are not
        # generated.
        if rc != 0:
            return rc
    return 0


def main() -> Optional[int]:
    verbose = 0

    # Entries are pairs of the form (arg, (fmt, dirspec)).
    #
    # arg is the name of the argument that selects the format. fmt is the
    # name of the format. dirspec is None if the output is a single file; if
    # the output needs a directory, it is a default path relative to the source
    # file (used when neither --outdir nor --outdir-<format> is given).
    arg_to_format = [('j', ('json', None)), ('c', ('compact', None)),
                     ('d', ('registers', None)), ('doc', ('doc', None)),
                     ('r', ('rtl', 'rtl')), ('s', ('dv', 'dv')),
                     ('f', ('fpv', 'fpv/vip')), ('cdefines', ('cdh', None)),
                     ('sec_cm_testplan', ('sec_cm_testplan', 'data')),
                     ('lint_top', ('lint_top', 'lint')),
                     ('rust', ('rs', None)), ('tock', ('trs', None)),
                     ('interfaces', ('interfaces', None)),
                     ('systemrdl', ('systemrdl', None)),
                     ('doc_html_old', ('doc_html_old', None))]

    parser = argparse.ArgumentParser(
        prog="regtool",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        usage=USAGE,
        description=DESC)
    parser.add_argument('input',
                        nargs='?',
                        metavar='file',
                        type=argparse.FileType('r'),
                        default=sys.stdin,
                        help='input file in Hjson type')
    parser.add_argument('-d',
                        action='store_true',
                        help='Output register documentation (markdown)')
    parser.add_argument('-a',
                        '--alias',
                        type=Path,
                        default=None,
                        help='Alias register file in Hjson type')
    parser.add_argument('-S',
                        '--scrub',
                        default=False,
                        action='store_true',
                        help='Scrub alias register definition')
    parser.add_argument('--cdefines',
                        '-D',
                        action='store_true',
                        help='Output C defines header')
    parser.add_argument('--rust',
                        '-R',
                        action='store_true',
                        help='Output Rust constants')
    parser.add_argument('--tock',
                        action='store_true',
                        help='Output Tock constants')
    parser.add_argument('--interfaces',
                        action='store_true',
                        help='Output interfaces documentation (markdown)')
    parser.add_argument('--doc-html-old',
                        action='store_true',
                        help='Output html documentation (depreciated)')
    parser.add_argument('--doc',
                        action='store_true',
                        help='Output source file documentation (markdown)')
    parser.add_argument('-j',
                        action='store_true',
                        help='Output as formatted JSON')
    parser.add_argument('-c', action='store_true', help='Output as JSON')
    parser.add_argument('-r',
                        action='store_true',
                        help='Output as SystemVerilog RTL')
    parser.add_argument('--sec-cm-testplan',
                        action='store_true',
                        help='Generate security countermeasures testplan.')
    parser.add_argument('--lint-top',
                        action='store_true',
                        help='Generate the lint-only top of a split IP.')
    parser.add_argument('-s',
                        action='store_true',
                        help='Output as UVM Register class')
    parser.add_argument('--systemrdl',
                        action='store_true',
                        help='Output a SystemRDL description')
    parser.add_argument('-f',
                        action='store_true',
                        help='Output as FPV CSR rw assertion module')
    parser.add_argument('--outdir',
                        '-t',
                        help='Target directory if only one directory format is selected. If '
                        'blank, the tool uses a default per format, e.g. ../rtl for -r and '
                        '../lint for --lint-top.')
    for arg_name, (fmt, dirspec) in arg_to_format:
        if dirspec is not None:
            flag = '-' + arg_name if len(arg_name) == 1 else '--' + arg_name.replace('_', '-')
            parser.add_argument('--outdir-' + fmt.replace('_', '-'),
                                help='Target directory for {}; tool uses ../{} if '
                                'blank.'.format(flag, dirspec))
    parser.add_argument(
        '--dv-base-names',
        nargs="+",
        help='Names or prefix for the DV register classes from which '
        'the register models are derived.')
    parser.add_argument('--outfile',
                        '-o',
                        type=argparse.FileType('w'),
                        default=sys.stdout,
                        help='Target filename for json, html, gfm.')
    parser.add_argument('--verbose',
                        '-v',
                        action='store_true',
                        help='Verbose and run validate twice')
    parser.add_argument('--quiet',
                        '-q',
                        action='store_true',
                        help='Log only errors, not warnings')
    parser.add_argument('--param',
                        '-p',
                        type=str,
                        default="",
                        help='''Change the Parameter values.
                                Only integer value is supported.
                                You can add multiple param arguments.

                                  Format: ParamA=ValA;ParamB=ValB
                                  ''')
    parser.add_argument('--version',
                        '-V',
                        action='store_true',
                        help='Show version')
    parser.add_argument('--novalidate',
                        action='store_true',
                        help='Skip validate, just output json')
    parser.add_argument('--node',
                        '-n',
                        type=str,
                        default="",
                        help='''Regblock node to generate.
                                By default, generate for all nodes.
                                ''')
    parser.add_argument(
        '--version-stamp',
        type=str,
        default=None,
        help=
        'If version stamping, the location of workspace version stamp file.')

    parser.add_argument('--vendor-specific-fields',
                        type=str,
                        default=None,
                        help='A hjson file describing vendor defined fields.')

    args = parser.parse_args()

    vendor_specific.extend_optional_fields(args.vendor_specific_fields)

    if args.version:
        version.show_and_exit(__file__, ["Hjson", "Mako"])

    log_format = "%(filename)s:%(lineno)d: %(levelname)s: %(message)s"
    verbose = args.verbose
    if verbose:
        log.basicConfig(format=log_format, level=log.DEBUG)
    elif args.quiet:
        log.basicConfig(format=log_format, level=log.ERROR)
    else:
        log.basicConfig(format=log_format)

    formats = [spec for arg_name, spec in arg_to_format if getattr(args, arg_name)]
    dir_formats = [(fmt, dirspec) for fmt, dirspec in formats if dirspec is not None]
    # Only directory formats can be combined in one call. Each of them needs its
    # own destination, so --outdir is only accepted for a single format.
    if len(formats) > 1 and len(dir_formats) != len(formats):
        log.error('Multiple output formats specified on command line ({}). '
                  'Only the directory formats ({}) can be combined.'.format(
                      ', '.join(fmt for fmt, _ in formats),
                      ', '.join(fmt for _, (fmt, dirspec) in arg_to_format if dirspec)))
        sys.exit(1)
    for fmt, _ in formats:
        if args.novalidate and fmt not in ('hjson', 'json', 'compact'):
            log.error('--novalidate only works with the JSON output formats, '
                      'not with the {} format.'.format(fmt))
            sys.exit(1)
    if len(dir_formats) > 1 and args.outdir is not None:
        log.error('--outdir cannot be used with several output formats ({}), '
                  'use --outdir-<format> instead.'.format(
                      ', '.join(fmt for fmt, _ in dir_formats)))
        sys.exit(1)

    # A per-format target directory must belong to a selected format.
    selected = [fmt for fmt, _ in formats]
    for _, (fmt, dirspec) in arg_to_format:
        if dirspec is None or getattr(args, 'outdir_' + fmt) is None:
            continue
        opt = '--outdir-' + fmt.replace('_', '-')
        if fmt not in selected:
            log.error('{} is given, but the {} format is not selected.'.format(opt, fmt))
            sys.exit(1)
        if args.outdir is not None:
            log.error('Use either --outdir or {}, not both.'.format(opt))
            sys.exit(1)

    # Split parameters into key=value pairs.
    raw_params = args.param.split(';') if args.param else []
    params = []
    for idx, raw_param in enumerate(raw_params):
        tokens = raw_param.split('=')
        if len(tokens) != 2:
            raise ValueError('Entry {} in list of parameter defaults to '
                             'apply is {!r}, which is not of the form '
                             'param=value.'.format(idx, raw_param))
        params.append((tokens[0], tokens[1]))

    if dir_formats:
        return gen_to_outdirs(args, dir_formats, params)
    fmt = formats[0][0] if formats else 'hjson'
    return gen_to_outfile(args, fmt, params)


if __name__ == '__main__':
    sys.exit(main())
