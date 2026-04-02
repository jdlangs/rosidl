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

#
# Generate rclcpp::TypeAdapter specializations from a YAML mapping file.
#
# :param target: target name for the generated adapter library
# :type target: string
# :param ADAPTER_MAPPING_FILE: path to the YAML mapping file
# :type ADAPTER_MAPPING_FILE: string
#
# @public
#
function(rosidl_generate_type_adapters target)
  cmake_parse_arguments(_ARG
    ""
    "ADAPTER_MAPPING_FILE"
    ""
    ${ARGN})

  if(NOT _ARG_ADAPTER_MAPPING_FILE)
    message(FATAL_ERROR
      "rosidl_generate_type_adapters() requires ADAPTER_MAPPING_FILE")
  endif()

  if(NOT IS_ABSOLUTE "${_ARG_ADAPTER_MAPPING_FILE}")
    set(_ARG_ADAPTER_MAPPING_FILE
      "${CMAKE_CURRENT_SOURCE_DIR}/${_ARG_ADAPTER_MAPPING_FILE}")
  endif()

  if(NOT EXISTS "${_ARG_ADAPTER_MAPPING_FILE}")
    message(FATAL_ERROR
      "rosidl_generate_type_adapters() mapping file not found: "
      "${_ARG_ADAPTER_MAPPING_FILE}")
  endif()

  find_package(Python3 REQUIRED COMPONENTS Interpreter)
  find_package(rclcpp REQUIRED)

  # Collect include paths for IDL lookup from ament index
  # Each entry is "package_name:/path/to/share/package_name"
  set(_include_paths "")
  _rosidl_type_adapter_collect_include_paths(_include_paths)

  # Output directory
  set(_output_dir "${CMAKE_CURRENT_BINARY_DIR}/rosidl_generator_type_adapter/${target}")

  # Write generator arguments JSON
  set(_gen_args_file "${CMAKE_CURRENT_BINARY_DIR}/${target}__type_adapter_args.json")
  _rosidl_type_adapter_write_args(
    "${_gen_args_file}"
    "${_ARG_ADAPTER_MAPPING_FILE}"
    "${_output_dir}"
    "${_include_paths}"
  )

  # Add custom command to generate the adapter headers
  add_custom_command(
    OUTPUT "${_output_dir}/type_adapters_generated.stamp"
    COMMAND Python3::Interpreter -m rosidl_generator_type_adapter.cli
      --generator-arguments-file "${_gen_args_file}"
    COMMAND ${CMAKE_COMMAND} -E touch "${_output_dir}/type_adapters_generated.stamp"
    DEPENDS "${_ARG_ADAPTER_MAPPING_FILE}" "${_gen_args_file}"
    COMMENT "Generating TypeAdapter headers for ${target}"
    VERBATIM
  )

  add_custom_target(${target}_generate
    DEPENDS "${_output_dir}/type_adapters_generated.stamp"
  )

  # Create an INTERFACE library for consumers to link against
  add_library(${target} INTERFACE)
  target_include_directories(${target} INTERFACE "${_output_dir}")
  target_link_libraries(${target} INTERFACE rclcpp::rclcpp)
  add_dependencies(${target} ${target}_generate)
endfunction()

#
# Internal: collect include paths for all known interface packages.
#
function(_rosidl_type_adapter_collect_include_paths out_var)
  set(_paths "")

  # Walk the ament prefix path to find packages with IDL files
  # Convert colon-separated env var to CMake semicolon-separated list
  string(REPLACE ":" ";" _ament_prefixes "$ENV{AMENT_PREFIX_PATH}")
  foreach(_prefix ${_ament_prefixes})
    set(_share_dir "${_prefix}/share")
    if(IS_DIRECTORY "${_share_dir}")
      file(GLOB _pkg_dirs "${_share_dir}/*")
      foreach(_pkg_dir ${_pkg_dirs})
        get_filename_component(_pkg_name "${_pkg_dir}" NAME)
        # Check if this package has IDL files
        if(IS_DIRECTORY "${_pkg_dir}/msg" OR IS_DIRECTORY "${_pkg_dir}/srv" OR
           IS_DIRECTORY "${_pkg_dir}/action")
          list(APPEND _paths "${_pkg_name}:${_pkg_dir}")
        endif()
      endforeach()
    endif()
  endforeach()

  # Also include any remote packages from the current build
  get_property(_remote_pkgs GLOBAL PROPERTY _ROSIDL_REMOTE_PACKAGES)
  foreach(_pkg ${_remote_pkgs})
    if(DEFINED ${_pkg}_REMOTE_IDL_DIR)
      list(APPEND _paths "${_pkg}:${${_pkg}_REMOTE_IDL_DIR}")
    endif()
  endforeach()

  set(${out_var} "${_paths}" PARENT_SCOPE)
endfunction()

#
# Internal: write the generator arguments JSON file.
#
function(_rosidl_type_adapter_write_args output_file mapping_file output_dir include_paths)
  # Convert include_paths list to JSON array
  set(_json_paths "")
  foreach(_path ${include_paths})
    string(APPEND _json_paths "    \"${_path}\",\n")
  endforeach()
  # Remove trailing comma+newline
  string(REGEX REPLACE ",\n$" "\n" _json_paths "${_json_paths}")

  file(WRITE "${output_file}"
"{\n\
  \"mapping_file\": \"${mapping_file}\",\n\
  \"output_dir\": \"${output_dir}\",\n\
  \"template_dir\": \"${rosidl_generator_type_adapter_TEMPLATE_DIR}\",\n\
  \"include_paths\": [\n\
${_json_paths}\
  ]\n\
}\n")
endfunction()
