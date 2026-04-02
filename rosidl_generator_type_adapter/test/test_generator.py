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

"""Tests for the TypeAdapter generator."""

import os
import pathlib
import tempfile

import yaml

from rosidl_generator_type_adapter import generate_type_adapters


def _get_std_msgs_share():
    """Get the share path for std_msgs."""
    # Try ament prefix path
    for prefix in os.environ.get('AMENT_PREFIX_PATH', '').split(':'):
        share = pathlib.Path(prefix) / 'share' / 'std_msgs'
        if (share / 'msg' / 'String.idl').exists():
            return str(share)
    raise RuntimeError('std_msgs not found in AMENT_PREFIX_PATH')


def _get_builtin_interfaces_share():
    """Get the share path for builtin_interfaces."""
    for prefix in os.environ.get('AMENT_PREFIX_PATH', '').split(':'):
        share = pathlib.Path(prefix) / 'share' / 'builtin_interfaces'
        if (share / 'msg' / 'Time.idl').exists():
            return str(share)
    raise RuntimeError('builtin_interfaces not found in AMENT_PREFIX_PATH')


def test_generate_string_adapter():
    """Test generating a TypeAdapter for std_msgs/msg/String."""
    template_dir = str(
        pathlib.Path(__file__).parent.parent / 'resource')
    std_msgs_share = _get_std_msgs_share()

    with tempfile.TemporaryDirectory() as tmpdir:
        # Write mapping file
        mapping = {
            'adapters': [{
                'native_type': 'test::MyString',
                'native_header': 'test/my_string.hpp',
                'ros_type': 'std_msgs/msg/String',
            }],
        }
        mapping_file = os.path.join(tmpdir, 'mapping.yaml')
        with open(mapping_file, 'w') as f:
            yaml.dump(mapping, f)

        output_dir = os.path.join(tmpdir, 'output')
        include_paths = [f'std_msgs:{std_msgs_share}']

        generated = generate_type_adapters(
            mapping_file=mapping_file,
            include_paths=include_paths,
            output_dir=output_dir,
            template_dir=template_dir,
        )

        assert len(generated) == 1
        content = pathlib.Path(generated[0]).read_text()

        # Verify key elements
        assert 'rclcpp::TypeAdapter<test::MyString, std_msgs::msg::String>' in content
        assert '#include "test/my_string.hpp"' in content
        assert '#include "std_msgs/msg/string.hpp"' in content
        assert 'dst.data = src.data;' in content
        assert 'convert_to_ros_message' in content
        assert 'convert_to_custom' in content


def test_generate_header_adapter():
    """Test generating a TypeAdapter for std_msgs/msg/Header (nested type)."""
    template_dir = str(
        pathlib.Path(__file__).parent.parent / 'resource')
    std_msgs_share = _get_std_msgs_share()
    builtin_share = _get_builtin_interfaces_share()

    with tempfile.TemporaryDirectory() as tmpdir:
        mapping = {
            'adapters': [{
                'native_type': 'test::MyHeader',
                'native_header': 'test/my_header.hpp',
                'ros_type': 'std_msgs/msg/Header',
            }],
        }
        mapping_file = os.path.join(tmpdir, 'mapping.yaml')
        with open(mapping_file, 'w') as f:
            yaml.dump(mapping, f)

        output_dir = os.path.join(tmpdir, 'output')
        include_paths = [
            f'std_msgs:{std_msgs_share}',
            f'builtin_interfaces:{builtin_share}',
        ]

        generated = generate_type_adapters(
            mapping_file=mapping_file,
            include_paths=include_paths,
            output_dir=output_dir,
            template_dir=template_dir,
        )

        assert len(generated) == 1
        content = pathlib.Path(generated[0]).read_text()

        # Header has a nested stamp field (builtin_interfaces::msg::Time)
        assert 'rclcpp::TypeAdapter<test::MyHeader, std_msgs::msg::Header>' in content
        # stamp field should use recursive conversion
        assert 'convert_to_ros_message(src.stamp, dst.stamp)' in content
        # frame_id field should be direct assignment
        assert 'dst.frame_id = src.frame_id;' in content


def test_empty_mapping():
    """Test with an empty mapping file."""
    template_dir = str(
        pathlib.Path(__file__).parent.parent / 'resource')

    with tempfile.TemporaryDirectory() as tmpdir:
        mapping = {'adapters': []}
        mapping_file = os.path.join(tmpdir, 'mapping.yaml')
        with open(mapping_file, 'w') as f:
            yaml.dump(mapping, f)

        generated = generate_type_adapters(
            mapping_file=mapping_file,
            include_paths=[],
            output_dir=os.path.join(tmpdir, 'output'),
            template_dir=template_dir,
        )

        assert len(generated) == 0
