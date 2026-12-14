import argparse
import os
import sys
import sysconfig._build_details


def main() -> None:
    parser = argparse.ArgumentParser(exit_on_error=False)
    parser.add_argument('location')
    parser.add_argument(
        '--schema-version',
        default='1.0',
        help='Schema version of the build-details.json file to generate.',
    )
    parser.add_argument(
        '--relative-paths',
        action='store_true',
        help='Whether to specify paths as absolute, or as relative paths to ``base_prefix``.',
    )
    parser.add_argument(
        '--config-file-path',
        default=None,
        help='If specified, ``base_prefix`` will be set as a relative path to the given config file path.',
    )
    parser.add_argument(
        '--installed-location',
        action='store_true',
        help='Use the path the file is installed to as ``--config-file-path``.',
    )

    args = parser.parse_args()

    if args.schema_version != '1.0':
        print(f'Unsuported schema version: {args.schema_version}', file=sys.stderr)
        sys.exit(1)

    if args.installed_location:
        # Not taken from the Makefile: `make install prefix=...` changes
        # LIBDEST, but not the prefix that sysconfig reports.
        args.config_file_path = os.path.join(
            sysconfig.get_path('stdlib'), 'build-details.json')

    sysconfig._build_details.generate(
        output_path=args.location,
        install_path=args.config_file_path,
        relative_paths=args.relative_paths,
    )


if __name__ == '__main__':
    main()
