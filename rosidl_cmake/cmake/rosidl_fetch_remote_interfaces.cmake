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
# Fetch IDL/interface files from a remote git repository or local directory.
#
# For each requested package, checks if it's already installed locally via
# find_package(). If not, clones the repository and collects interface files
# and dependency information.
#
# Supports two source layouts:
#   1. Real ROS package repos with .msg/.srv/.action files and package.xml
#   2. Registry repos with pre-converted .idl files and a DEPS file
#
# :param GIT_URL: git URL or local directory path to fetch from
# :type GIT_URL: string
# :param REGISTRY_URL: alias for GIT_URL (for readability with registry repos)
# :type REGISTRY_URL: string
# :param GIT_TAG: branch, tag, or commit hash (default: "main")
# :type GIT_TAG: string
# :param PACKAGES: list of package names to fetch
# :type PACKAGES: list of strings
#
# Sets per-package variables in parent scope:
#   ${package}_FOUND TRUE
#   ${package}_REMOTE_IDL_DIR <path to package root>
#   ${package}_REMOTE_INTERFACE_FILES <list of interface files>
#   ${package}_REMOTE_DEPENDENCIES <list of dependency package names>
#
# Appends to global property _ROSIDL_REMOTE_PACKAGES.
#
# @public
#
function(rosidl_fetch_remote_interfaces)
  cmake_parse_arguments(_ARG
    ""
    "GIT_URL;REGISTRY_URL;GIT_TAG"
    "PACKAGES"
    ${ARGN})

  if(_ARG_UNPARSED_ARGUMENTS)
    message(FATAL_ERROR
      "rosidl_fetch_remote_interfaces() called with unused arguments: "
      "${_ARG_UNPARSED_ARGUMENTS}")
  endif()

  # REGISTRY_URL is an alias for GIT_URL
  if(_ARG_REGISTRY_URL AND NOT _ARG_GIT_URL)
    set(_ARG_GIT_URL "${_ARG_REGISTRY_URL}")
  endif()

  if(NOT _ARG_GIT_URL)
    message(FATAL_ERROR
      "rosidl_fetch_remote_interfaces() requires GIT_URL or REGISTRY_URL")
  endif()

  if(NOT _ARG_PACKAGES)
    message(FATAL_ERROR
      "rosidl_fetch_remote_interfaces() requires PACKAGES")
  endif()

  if(NOT _ARG_GIT_TAG)
    set(_ARG_GIT_TAG "main")
  endif()

  set(_base_dir "${CMAKE_CURRENT_BINARY_DIR}/_rosidl_remote")

  # Determine clone directory
  if(IS_DIRECTORY "${_ARG_GIT_URL}")
    # Local directory — use directly
    set(_clone_dir "${_ARG_GIT_URL}")
    message(STATUS "rosidl_fetch: using local directory ${_clone_dir}")
  else()
    # Remote URL — clone into build tree
    # Sanitize URL for use as directory name
    string(REGEX REPLACE "[^a-zA-Z0-9_-]" "_" _sanitized_url "${_ARG_GIT_URL}")
    set(_clone_dir "${_base_dir}/${_sanitized_url}")

    find_package(Git QUIET REQUIRED)

    if(NOT EXISTS "${_clone_dir}/.git")
      message(STATUS "rosidl_fetch: cloning ${_ARG_GIT_URL} (${_ARG_GIT_TAG}) ...")
      file(MAKE_DIRECTORY "${_base_dir}")
      execute_process(
        COMMAND "${GIT_EXECUTABLE}" clone
          --depth 1 --branch "${_ARG_GIT_TAG}"
          "${_ARG_GIT_URL}" "${_clone_dir}"
        RESULT_VARIABLE _git_result
        ERROR_VARIABLE _git_error
        OUTPUT_QUIET
      )
      if(NOT _git_result EQUAL 0)
        message(FATAL_ERROR
          "rosidl_fetch: git clone failed for ${_ARG_GIT_URL} "
          "(tag: ${_ARG_GIT_TAG}):\n${_git_error}")
      endif()
    else()
      message(STATUS "rosidl_fetch: updating ${_clone_dir} to ${_ARG_GIT_TAG} ...")
      execute_process(
        COMMAND "${GIT_EXECUTABLE}" fetch --depth 1 origin "${_ARG_GIT_TAG}"
        WORKING_DIRECTORY "${_clone_dir}"
        RESULT_VARIABLE _git_result
        ERROR_VARIABLE _git_error
        OUTPUT_QUIET
      )
      if(NOT _git_result EQUAL 0)
        message(WARNING
          "rosidl_fetch: git fetch failed for ${_ARG_GIT_URL}, "
          "using existing checkout:\n${_git_error}")
      else()
        execute_process(
          COMMAND "${GIT_EXECUTABLE}" checkout FETCH_HEAD
          WORKING_DIRECTORY "${_clone_dir}"
          RESULT_VARIABLE _git_result
          OUTPUT_QUIET ERROR_QUIET
        )
      endif()
    endif()
  endif()

  # Resolve each requested package
  foreach(_pkg ${_ARG_PACKAGES})
    _rosidl_fetch_resolve_package("${_pkg}" "${_clone_dir}")
    # Propagate variables set by the resolve function to our caller's scope.
    # _rosidl_fetch_resolve_package sets them in PARENT_SCOPE (our scope),
    # but we're also a function so we must re-export to the user's scope.
    if(${_pkg}_FOUND)
      set(${_pkg}_FOUND "${${_pkg}_FOUND}" PARENT_SCOPE)
      set(${_pkg}_REMOTE_IDL_DIR "${${_pkg}_REMOTE_IDL_DIR}" PARENT_SCOPE)
      set(${_pkg}_REMOTE_INTERFACE_FILES "${${_pkg}_REMOTE_INTERFACE_FILES}" PARENT_SCOPE)
      set(${_pkg}_REMOTE_DEPENDENCIES "${${_pkg}_REMOTE_DEPENDENCIES}" PARENT_SCOPE)
    endif()
  endforeach()
endfunction()

#
# Internal: resolve a single package from the clone directory.
#
# Auto-detects the package root directory and source layout, collects
# interface files and parses dependencies.
#
function(_rosidl_fetch_resolve_package package clone_dir)
  # Check if already installed locally
  find_package(${package} QUIET)
  if(${package}_FOUND)
    message(STATUS "rosidl_fetch: ${package} found locally, skipping remote fetch")
    return()
  endif()

  # Auto-detect package root
  # Try monorepo/registry layout first: ${clone_dir}/${package}/
  # Then single-package repo: ${clone_dir}/
  set(_pkg_dir "")
  if(IS_DIRECTORY "${clone_dir}/${package}")
    set(_pkg_dir "${clone_dir}/${package}")
  elseif(
    EXISTS "${clone_dir}/package.xml" OR
    EXISTS "${clone_dir}/DEPS" OR
    IS_DIRECTORY "${clone_dir}/msg" OR
    IS_DIRECTORY "${clone_dir}/srv" OR
    IS_DIRECTORY "${clone_dir}/action"
  )
    set(_pkg_dir "${clone_dir}")
  endif()

  if("${_pkg_dir}" STREQUAL "")
    message(FATAL_ERROR
      "rosidl_fetch: could not find package '${package}' in ${clone_dir}. "
      "Expected either ${clone_dir}/${package}/ (monorepo) or interface files "
      "directly in ${clone_dir}/ (single-package repo).")
  endif()

  message(STATUS "rosidl_fetch: found ${package} at ${_pkg_dir}")

  # Collect interface files
  set(_interface_files "")
  foreach(_subdir msg srv action)
    foreach(_ext .msg .srv .action .idl)
      file(GLOB _files "${_pkg_dir}/${_subdir}/*${_ext}")
      list(APPEND _interface_files ${_files})
    endforeach()
  endforeach()

  if(NOT _interface_files)
    message(FATAL_ERROR
      "rosidl_fetch: no interface files found for package '${package}' "
      "in ${_pkg_dir}")
  endif()

  list(LENGTH _interface_files _nfiles)
  message(STATUS "rosidl_fetch: ${package} has ${_nfiles} interface files")

  # Parse dependencies
  set(_dependencies "")

  if(EXISTS "${_pkg_dir}/DEPS")
    # Registry format: one package name per line
    file(STRINGS "${_pkg_dir}/DEPS" _dependencies)
    # Filter out empty lines and comments
    list(FILTER _dependencies EXCLUDE REGEX "^(#.*|)$")
  elseif(EXISTS "${_pkg_dir}/package.xml")
    # ROS package format: parse depend tags from package.xml
    _rosidl_fetch_parse_package_xml_deps("${_pkg_dir}/package.xml" _dependencies)
  endif()

  if(_dependencies)
    message(STATUS "rosidl_fetch: ${package} depends on: ${_dependencies}")
  endif()

  # Export to parent scope
  set(${package}_FOUND TRUE PARENT_SCOPE)
  set(${package}_REMOTE_IDL_DIR "${_pkg_dir}" PARENT_SCOPE)
  set(${package}_REMOTE_INTERFACE_FILES "${_interface_files}" PARENT_SCOPE)
  set(${package}_REMOTE_DEPENDENCIES "${_dependencies}" PARENT_SCOPE)

  # Append to global list of remote packages
  set_property(GLOBAL APPEND PROPERTY _ROSIDL_REMOTE_PACKAGES "${package}")
endfunction()

#
# Internal: parse dependency package names from a package.xml file.
#
# Extracts package names from <depend>, <build_depend>, and <exec_depend>
# tags, filtered to interface-like packages (names matching common patterns).
#
function(_rosidl_fetch_parse_package_xml_deps package_xml_path out_var)
  file(READ "${package_xml_path}" _xml_content)

  set(_all_deps "")

  # Extract package names from depend/build_depend/exec_depend tags
  foreach(_tag depend build_depend exec_depend)
    string(REGEX MATCHALL
      "<${_tag}>([^<]+)</${_tag}>"
      _matches "${_xml_content}")
    foreach(_match ${_matches})
      string(REGEX REPLACE
        "<${_tag}>([^<]+)</${_tag}>" "\\1"
        _dep_name "${_match}")
      string(STRIP "${_dep_name}" _dep_name)
      list(APPEND _all_deps "${_dep_name}")
    endforeach()
  endforeach()

  list(REMOVE_DUPLICATES _all_deps)

  # Filter to interface-like packages
  set(_filtered_deps "")
  foreach(_dep ${_all_deps})
    if(_dep MATCHES "(_msgs|_srvs|_interfaces|_actions)$" OR
       _dep MATCHES "^(builtin_interfaces|unique_identifier_msgs|action_msgs|service_msgs|type_description_interfaces)$")
      list(APPEND _filtered_deps "${_dep}")
    endif()
  endforeach()

  set(${out_var} "${_filtered_deps}" PARENT_SCOPE)
endfunction()
