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

"""Generate rclcpp::TypeAdapter and Python converters from a YAML mapping."""

import pathlib
import re
from typing import List

import yaml

from rosidl_parser.definition import (
    AbstractNestedType,
    Array,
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
    Generate C++ TypeAdapter headers and Python converter modules.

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

    pkg_paths = _build_pkg_paths(include_paths)
    output_path = pathlib.Path(output_dir)
    output_path.mkdir(parents=True, exist_ok=True)
    template_path = pathlib.Path(template_dir)

    generated_files = []

    for adapter in adapters:
        ros_type_str = adapter['ros_type']
        pkg_name, subfolder, type_name = _parse_ros_type(ros_type_str)
        message = _find_message(pkg_name, subfolder, type_name, pkg_paths)
        fields = [_classify_field(m) for m in message.structure.members]

        # Generate C++ adapter if native_type is specified
        if 'native_type' in adapter:
            generated_files.extend(
                _generate_cpp_adapter(
                    adapter, message, fields, pkg_name, subfolder,
                    type_name, output_path, template_path))

        # Generate Python converter if native_py_type is specified
        if 'native_py_type' in adapter:
            generated_files.extend(
                _generate_python_converter(
                    adapter, message, fields, pkg_name, subfolder,
                    type_name, output_path, template_path))

    return generated_files


def _build_pkg_paths(include_paths):
    """Build package name -> share directory path lookup."""
    pkg_paths = {}
    for entry in include_paths:
        pkg_name, path = entry.split(':', 1)
        pkg_paths[pkg_name] = pathlib.Path(path)
    return pkg_paths


def _parse_ros_type(ros_type_str):
    """Parse 'package/subfolder/TypeName' into components."""
    parts = ros_type_str.split('/')
    if len(parts) != 3:
        raise ValueError(
            f"ros_type must be 'package/subfolder/TypeName', got: {ros_type_str}")
    return parts[0], parts[1], parts[2]


def _find_message(pkg_name, subfolder, type_name, pkg_paths):
    """Find and parse a message from an IDL file."""
    if pkg_name not in pkg_paths:
        raise ValueError(
            f"Package '{pkg_name}' not found in include paths. "
            f"Available: {list(pkg_paths.keys())}")

    idl_rel = pathlib.Path(subfolder) / f'{type_name}.idl'
    idl_locator = IdlLocator(pkg_paths[pkg_name], idl_rel)
    idl_content = parse_idl_file(idl_locator)

    messages = idl_content.content.get_elements_of_type(Message)
    if not messages:
        raise ValueError(
            f"No message definition found in IDL for {pkg_name}/{subfolder}/{type_name}")
    return messages[0]


def _generate_cpp_adapter(adapter, message, fields, pkg_name, subfolder,
                          type_name, output_path, template_path):
    """Generate a C++ TypeAdapter header."""
    native_type = adapter['native_type']
    native_header = adapter['native_header']

    ros_type_cpp = _namespaced_type_to_cpp(message.structure.namespaced_type)
    ros_type_header = _ros_type_to_header_path(message.structure.namespaced_type)

    output_file_name = f'{pkg_name}__{subfolder}__{type_name}__type_adapter.hpp'
    output_file = output_path / output_file_name
    include_guard = output_file_name.upper().replace('.', '_').replace('/', '_')

    template_text = (template_path / 'msg__type_adapter.hpp.em').read_text()

    em.Interpreter._wasProxyInstalled = False
    result = em.expand(template_text, {
        'native_type': native_type,
        'native_header': native_header,
        'ros_type_cpp': ros_type_cpp,
        'ros_type_header': ros_type_header,
        'fields': fields,
        'include_guard': include_guard,
    })
    output_file.write_text(result)
    return [str(output_file)]


def _generate_python_converter(adapter, message, fields, pkg_name, subfolder,
                               type_name, output_path, template_path):
    """Generate a Python converter module."""
    native_py_type = adapter['native_py_type']
    native_py_module = adapter['native_py_module']

    # Split native_py_type into module + class for the from_ros import
    native_py_class = native_py_type.rsplit('.', 1)[-1]

    # ROS Python import path: e.g. std_msgs.msg -> String
    ros_import_path = f'{pkg_name}.{subfolder}'
    ros_class = type_name

    # Build converter module name for nested type references
    # e.g. builtin_interfaces/msg/Time -> builtin_interfaces__msg__Time__converter
    for field in fields:
        if field.is_namespaced and hasattr(field, '_ros_namespaces'):
            ns = field._ros_namespaces
            field.ros_converter_module = (
                f'{ns[0]}__{ns[1]}__{field._ros_type_name}__converter')
        elif field.is_sequence_of_namespaced and hasattr(field, '_ros_namespaces'):
            ns = field._ros_namespaces
            field.ros_converter_module = (
                f'{ns[0]}__{ns[1]}__{field._ros_type_name}__converter')

    output_file_name = f'{pkg_name}__{subfolder}__{type_name}__converter.py'
    output_file = output_path / output_file_name

    template_text = (template_path / 'msg__type_adapter.py.em').read_text()

    em.Interpreter._wasProxyInstalled = False
    result = em.expand(template_text, {
        'native_py_type': native_py_type,
        'native_py_module': native_py_module,
        'native_py_class': native_py_class,
        'ros_type_str': f'{pkg_name}/{subfolder}/{type_name}',
        'ros_import_path': ros_import_path,
        'ros_class': ros_class,
        'fields': fields,
    })
    output_file.write_text(result)
    return [str(output_file)]


class FieldDescriptor:
    """Describes a single field for template expansion."""

    def __init__(self, name, is_primitive, is_namespaced, is_sequence_of_namespaced,
                 is_array_of_primitive, is_sequence_of_primitive,
                 ros_cpp_type='', native_cpp_type='',
                 ros_elem_cpp_type='', native_elem_cpp_type='',
                 array_size=0, ros_converter_module=''):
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
        self.ros_converter_module = ros_converter_module


def _classify_field(member):
    """Classify an IDL member into a FieldDescriptor."""
    name = member.name
    t = member.type

    if isinstance(t, AbstractNestedType):
        value_type = t.value_type
        if isinstance(value_type, NamespacedType):
            ros_elem = _namespaced_type_to_cpp(value_type)
            ns = [str(n) for n in value_type.namespaces]
            converter_mod = f'{ns[0]}__{ns[1]}__{value_type.name}__converter' if len(ns) >= 2 else ''
            fd = FieldDescriptor(
                name=name,
                is_primitive=False,
                is_namespaced=False,
                is_sequence_of_namespaced=True,
                is_array_of_primitive=False,
                is_sequence_of_primitive=False,
                ros_elem_cpp_type=ros_elem,
                native_elem_cpp_type=ros_elem,
                ros_converter_module=converter_mod,
            )
            fd._ros_namespaces = ns
            fd._ros_type_name = value_type.name
            return fd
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

    if isinstance(t, NamespacedType):
        ros_cpp = _namespaced_type_to_cpp(t)
        ns = [str(n) for n in t.namespaces]
        converter_mod = f'{ns[0]}__{ns[1]}__{t.name}__converter' if len(ns) >= 2 else ''
        fd = FieldDescriptor(
            name=name,
            is_primitive=False,
            is_namespaced=True,
            is_sequence_of_namespaced=False,
            is_array_of_primitive=False,
            is_sequence_of_primitive=False,
            ros_cpp_type=ros_cpp,
            native_cpp_type=ros_cpp,
            ros_converter_module=converter_mod,
        )
        fd._ros_namespaces = ns
        fd._ros_type_name = t.name
        return fd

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


def _ros_type_to_header_path(namespaced_type):
    """Convert a NamespacedType to its C++ header include path."""
    parts = [str(ns) for ns in namespaced_type.namespaces]
    parts.append(_camel_to_snake(namespaced_type.name))
    return '/'.join(parts) + '.hpp'


def _camel_to_snake(name):
    """Convert CamelCase to snake_case."""
    s1 = re.sub('(.)([A-Z][a-z]+)', r'\1_\2', name)
    return re.sub('([a-z0-9])([A-Z])', r'\1_\2', s1).lower()
