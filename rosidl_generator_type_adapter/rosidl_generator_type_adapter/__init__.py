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

"""Generate rclcpp::TypeAdapter specializations from a YAML mapping file."""

import pathlib
from typing import List

import yaml

from rosidl_parser.definition import (
    AbstractGenericString,
    AbstractNestedType,
    AbstractSequence,
    Array,
    BasicType,
    Message,
    NamespacedType,
)
from rosidl_parser.parser import parse_idl_file
from rosidl_parser.definition import IdlLocator

import em


def generate_type_adapters(
    mapping_file: str,
    include_paths: List[str],
    output_dir: str,
    template_dir: str,
) -> List[str]:
    """
    Generate TypeAdapter specialization headers.

    :param mapping_file: Path to YAML adapter mapping file.
    :param include_paths: List of 'package_name:path' tuples for IDL lookup.
    :param output_dir: Directory to write generated files.
    :param template_dir: Directory containing .em templates.
    :returns: List of generated file paths.
    """
    with open(mapping_file, 'r') as f:
        config = yaml.safe_load(f)

    adapters = config.get('adapters', [])
    if not adapters:
        return []

    # Build lookup: package_name -> share directory path
    pkg_paths = {}
    for entry in include_paths:
        pkg_name, path = entry.split(':', 1)
        pkg_paths[pkg_name] = pathlib.Path(path)

    template_path = pathlib.Path(template_dir) / 'msg__type_adapter.hpp.em'
    template_text = template_path.read_text()

    output_path = pathlib.Path(output_dir)
    output_path.mkdir(parents=True, exist_ok=True)

    generated_files = []

    for adapter in adapters:
        native_type = adapter['native_type']
        native_header = adapter['native_header']
        ros_type_str = adapter['ros_type']  # e.g. "std_msgs/msg/Header"

        # Parse ros_type string
        parts = ros_type_str.split('/')
        if len(parts) != 3:
            raise ValueError(
                f"ros_type must be 'package/subfolder/TypeName', got: {ros_type_str}")
        pkg_name, subfolder, type_name = parts

        # Find and parse the IDL
        if pkg_name not in pkg_paths:
            raise ValueError(
                f"Package '{pkg_name}' not found in include paths. "
                f"Available: {list(pkg_paths.keys())}")

        idl_rel = pathlib.Path(subfolder) / f'{type_name}.idl'
        idl_locator = IdlLocator(pkg_paths[pkg_name], idl_rel)
        idl_content = parse_idl_file(idl_locator)

        # Find the message definition
        messages = idl_content.content.get_elements_of_type(Message)
        if not messages:
            raise ValueError(
                f"No message definition found in IDL for {ros_type_str}")
        message = messages[0]

        # Build field descriptors
        fields = []
        for member in message.structure.members:
            field = _classify_field(member)
            fields.append(field)

        # Build C++ type names
        ros_type_cpp = '::'.join(
            [str(ns) for ns in message.structure.namespaced_type.namespaces]
            + [message.structure.namespaced_type.name])
        ros_type_header = '/'.join(
            [str(ns) for ns in message.structure.namespaced_type.namespaces]
            + [_camel_to_snake(message.structure.namespaced_type.name)])
        ros_type_header = f'{ros_type_header}.hpp'

        # Generate using empy
        output_file_name = (
            f'{pkg_name}__{subfolder}__{type_name}__type_adapter.hpp')
        output_file = output_path / output_file_name

        # Build include guard
        include_guard = output_file_name.upper().replace('.', '_').replace('/', '_')

        # Reset empy's stdout proxy tracking to avoid "proxy lost" errors
        # when running multiple expansions in the same process (e.g. in tests).
        em.Interpreter._wasProxyInstalled = False

        result = em.expand(
            template_text,
            {
                'native_type': native_type,
                'native_header': native_header,
                'ros_type_cpp': ros_type_cpp,
                'ros_type_header': ros_type_header,
                'fields': fields,
                'include_guard': include_guard,
            },
        )
        output_file.write_text(result)

        generated_files.append(str(output_file))

    return generated_files


class FieldDescriptor:
    """Describes a single field for template expansion."""

    def __init__(self, name, is_primitive, is_namespaced, is_sequence_of_namespaced,
                 is_array_of_primitive, is_sequence_of_primitive,
                 ros_cpp_type='', native_cpp_type='',
                 ros_elem_cpp_type='', native_elem_cpp_type='',
                 array_size=0):
        self.name = name
        self.is_primitive = is_primitive
        self.is_namespaced = is_namespaced
        self.is_sequence_of_namespaced = is_sequence_of_namespaced
        self.is_array_of_primitive = is_array_of_primitive
        self.is_sequence_of_primitive = is_sequence_of_primitive
        self.ros_cpp_type = ros_cpp_type
        self.native_cpp_type = native_cpp_type
        self.ros_elem_cpp_type = ros_elem_cpp_type
        self.native_elem_cpp_type = native_elem_cpp_type
        self.array_size = array_size


def _classify_field(member):
    """Classify an IDL member into a FieldDescriptor."""
    name = member.name
    t = member.type

    # Handle nested types (Array, Sequence)
    if isinstance(t, AbstractNestedType):
        value_type = t.value_type
        if isinstance(value_type, NamespacedType):
            ros_elem = _namespaced_type_to_cpp(value_type)
            return FieldDescriptor(
                name=name,
                is_primitive=False,
                is_namespaced=False,
                is_sequence_of_namespaced=True,
                is_array_of_primitive=False,
                is_sequence_of_primitive=False,
                ros_elem_cpp_type=ros_elem,
                native_elem_cpp_type=ros_elem,
            )
        else:
            is_array = isinstance(t, Array)
            return FieldDescriptor(
                name=name,
                is_primitive=False,
                is_namespaced=False,
                is_sequence_of_namespaced=False,
                is_array_of_primitive=is_array,
                is_sequence_of_primitive=not is_array,
                array_size=t.size if is_array else 0,
            )

    # Namespaced type (another message)
    if isinstance(t, NamespacedType):
        ros_cpp = _namespaced_type_to_cpp(t)
        return FieldDescriptor(
            name=name,
            is_primitive=False,
            is_namespaced=True,
            is_sequence_of_namespaced=False,
            is_array_of_primitive=False,
            is_sequence_of_primitive=False,
            ros_cpp_type=ros_cpp,
            native_cpp_type=ros_cpp,
        )

    # Primitive (BasicType or string types)
    return FieldDescriptor(
        name=name,
        is_primitive=True,
        is_namespaced=False,
        is_sequence_of_namespaced=False,
        is_array_of_primitive=False,
        is_sequence_of_primitive=False,
    )


def _namespaced_type_to_cpp(t):
    """Convert a NamespacedType to C++ qualified name."""
    return '::'.join([str(ns) for ns in t.namespaces] + [t.name])


def _camel_to_snake(name):
    """Convert CamelCase to snake_case."""
    import re
    s1 = re.sub('(.)([A-Z][a-z]+)', r'\1_\2', name)
    return re.sub('([a-z0-9])([A-Z])', r'\1_\2', s1).lower()
