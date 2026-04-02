# Copyright 2025 Open Source Robotics Foundation, Inc.
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""CLI entry point for the TypeAdapter generator."""

import argparse
import json
import sys

from rosidl_generator_type_adapter import generate_type_adapters


def main(argv=None):
    if argv is None:
        argv = sys.argv[1:]

    parser = argparse.ArgumentParser(
        description='Generate rclcpp::TypeAdapter specializations')
    parser.add_argument(
        '--generator-arguments-file',
        required=True,
        help='Path to JSON file with generator arguments')
    args = parser.parse_args(argv)

    with open(args.generator_arguments_file, 'r') as f:
        generator_args = json.load(f)

    generated = generate_type_adapters(
        mapping_file=generator_args['mapping_file'],
        include_paths=generator_args['include_paths'],
        output_dir=generator_args['output_dir'],
        template_dir=generator_args['template_dir'],
    )

    for path in generated:
        print(path)


if __name__ == '__main__':
    main()
