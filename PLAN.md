# Plan: Remote Interface Fetching & TypeAdapter Generation

## Goal

### The problem

Today, two ROS2 packages can only communicate if they share a build-time (and
runtime) dependency on a common interface package — e.g. both must depend on
`std_msgs` to exchange a `Header`. This coupling means:

- Every package in a workspace must have all its interface dependencies
  available locally, even if it only uses a handful of message types.
- Non-ROS applications that want to interact with a ROS system must pull in the
  full ROS build toolchain and interface packages just to speak the wire
  protocol.
- There's no way to agree on a message schema without agreeing on a shared
  binary artifact.

### The vision

Decouple communication from package co-installation. Two packages — or a ROS
package and a non-ROS application — should be able to communicate if they agree
on the *structure* of their messages, not on a shared compiled dependency.

Concretely, a downstream package should be able to:

1. Declare that it needs types from `std_msgs` (or any interface package)
   without having that package installed locally.
2. Have the build system fetch the IDL definitions from a well-known remote
   location (a git repository acting as a registry).
3. Get the full generated ROS types (C/C++ structs, typesupport, type
   descriptions, hashes) produced locally in its own build tree — wire-
   compatible with any other node using the same IDL.
4. Define its own native application types and get auto-generated conversion
   code (via `rclcpp::TypeAdapter` in C++ or `to_ros()`/`from_ros()` in Python)
   so application code never touches ROS types directly.

This is feasible because the existing rosidl infrastructure already supports it
structurally:

- **Type hashes (RIHS01)** are computed purely from IDL structure. Two
  independently generated types from the same IDL produce identical hashes and
  identical CDR wire layouts — the middleware can't tell them apart.
- **The generation pipeline** cleanly separates "get IDL files" from "generate
  from IDL files." Generators receive dependency IDL as `package_name:path`
  tuples via JSON and don't care how those files were obtained.
- **`rclcpp::TypeAdapter`** already provides the runtime hook for transparent
  custom-type-to-ROS-type conversion on publishers and subscribers. It exists
  but has zero auto-generation tooling today — every adapter is hand-written.

### What this plan delivers (V1)

A first version scoped entirely to this repository (`rosidl`):

- A CMake module that fetches IDL from a remote git registry, falling back to
  locally installed packages when available (no duplicate symbols).
- Local generation of foreign package types when the real package isn't
  installed.
- A new `rosidl_generator_type_adapter` package that auto-generates
  `rclcpp::TypeAdapter` specializations (C++) and `to_ros()`/`from_ros()`
  converter functions (Python) from a YAML mapping file.

No changes to rclcpp, rcl, rmw, or any DDS implementation are required. The
generated types are wire-identical to normally-installed ones.

### Architecture: generation vs consumption

The core logic — fetching IDL, resolving transitive dependencies, invoking
generators, producing TypeAdapter code — is implemented in Python inside
`rosidl_cli` and the generator packages. The CMake integration in `rosidl_cmake`
is a thin wrapper that calls into this Python layer during the build.

V1 targets **inline generation within a ROS/ament build** (the CMake path). But
the separation is intentional: in the future, the same Python logic could be
exposed as a standalone CLI command (`rosidl generate-remote ...`) that outputs a
self-contained, ament-free CMake package. A non-ROS application would run that
command once (needing only Python + the rosidl Python packages), then use the
output in a plain CMake build with `rclcpp` installed from binary packages. This
avoids requiring ament_cmake or colcon in the non-ROS package's build, though
the runtime dependency on the ROS communication stack (rclcpp, rcl, rmw, DDS)
remains.

## Design Decisions

### Source formats
The fetch module supports two source layouts:

**1. Real ROS package repos** — the repo (or a subdirectory) is a standard ROS
package with `.msg`/`.srv`/`.action` files and a `package.xml`. Dependencies
are parsed from `<depend>`, `<build_depend>`, and `<exec_depend>` tags in
`package.xml`, filtered to interface-like packages (names matching `*_msgs`,
`*_srvs`, `*_interfaces`, etc.). The `.msg` files are passed through
`rosidl_adapter` during generation, just like a normal ROS build.

**2. Registry repos** — a curated git repository with pre-converted `.idl`
files:
```
<package_name>/
  msg/<TypeName>.idl
  srv/<TypeName>.idl
  action/<TypeName>.idl
  DEPS            # one package name per line (direct dependencies)
```

Both layouts are auto-detected: if a `package.xml` exists, deps are parsed from
it; if a `DEPS` file exists, deps are read from that.

The fetch function accepts a `GIT_TAG` parameter (branch, tag, or commit hash)
for reproducible builds. When a commit hash is used, the fetched IDL is pinned
to an exact version. For local testing, the registry can also be a plain
directory path.

### Fallback behavior
`rosidl_fetch_remote_interfaces()` calls `find_package(<pkg> QUIET)` first. If
the package is already installed, the fetch is skipped entirely and the installed
package is used. This means:
- No duplicate symbols when the real package is present
- Works in a full ROS workspace with zero behavior change
- Only fetches what's genuinely missing

### Foreign type generation
When a dependency is fetched remotely, the user's package must also generate the
C/C++ code for those types (since no installed library exists). This is done by
running `rosidl_generate_interfaces()` for each fetched package as a sub-build
within the user's package build tree. The generated libraries are linked as
private dependencies.

### TypeAdapter generation
A new `rosidl_generator_type_adapter` package produces:
- **C++**: `rclcpp::TypeAdapter<CustomType, ROSType>` template specializations
  with field-by-field `convert_to_ros_message` / `convert_to_custom` functions
- **Python**: `to_ros()` / `from_ros()` free functions per type pair

The generator is driven by a user-supplied mapping file that declares which
native types adapt to which ROS types and where the native type's header lives.

### Mapping file format
A YAML file (e.g. `type_adapters.yaml`) in the user's package:
```yaml
adapters:
  - native_type: my_app::Header
    native_header: my_app/header.hpp
    ros_type: std_msgs/msg/Header
  - native_type: my_app::Time
    native_header: my_app/time.hpp
    ros_type: builtin_interfaces/msg/Time
```

Field mapping is **convention-based**: fields with matching names are mapped
automatically. A build error is emitted if a ROS field has no matching native
field (and vice versa — unless marked optional in a future version).

---

## Checkpoint 1+2: Remote IDL Fetching & Foreign Type Generation [IMPLEMENTED]

**New file**: `rosidl_cmake/cmake/rosidl_fetch_remote_interfaces.cmake`

Implements a CMake function:
```cmake
rosidl_fetch_remote_interfaces(
  GIT_URL <git_url_or_local_path>
  [GIT_TAG <branch_tag_or_commit_hash>]   # default: "main"
  PACKAGES pkg1 pkg2 ...
)
```

`REGISTRY_URL` is accepted as an alias for `GIT_URL` for readability when
pointing at a registry-format repo.

Logic (pseudocode):
```
function rosidl_fetch_remote_interfaces():
    set base_dir = ${CMAKE_CURRENT_BINARY_DIR}/_rosidl_remote

    if GIT_URL is a local directory path:
        set clone_dir = GIT_URL  # use directly, no clone
    else:
        set clone_dir = ${base_dir}/<sanitized_url>
        if not exists ${clone_dir}/.git:
            git clone --depth 1 --branch ${GIT_TAG} ${GIT_URL} ${clone_dir}
        else:
            git fetch + checkout ${GIT_TAG}

    for each package in PACKAGES:
        _rosidl_fetch_resolve_package(${package} ${clone_dir})

function _rosidl_fetch_resolve_package(package, clone_dir):
    find_package(${package} QUIET)
    if found:
        return  # use installed version

    # Auto-detect package root: try ${clone_dir}/${package}/ first
    # (monorepo/registry), then ${clone_dir}/ itself (single-package repo).
    # A directory is a valid package root if it has package.xml, DEPS,
    # or any of msg/ srv/ action/ subdirectories.
    pkg_dir = <detected root>

    # Collect interface files: glob msg/*.msg, srv/*.srv, action/*.action,
    # and *.idl variants from the package root.
    interface_files = glob(${pkg_dir}/{msg,srv,action}/*.{msg,srv,action,idl})

    # Parse deps: if DEPS file exists, read it (one name per line).
    # If package.xml exists, extract <depend>/<build_depend>/<exec_depend>
    # filtered to interface-like package names (*_msgs, *_interfaces, etc.).
    dependencies = parse_deps(${pkg_dir})

    # Export to parent scope
    set(${package}_FOUND TRUE)
    set(${package}_REMOTE_IDL_DIR ${pkg_dir})
    set(${package}_REMOTE_INTERFACE_FILES ${interface_files})
    set(${package}_REMOTE_DEPENDENCIES ${dependencies})
    append to global property _ROSIDL_REMOTE_PACKAGES
```

Note: unlike the installed-package variables (`_IDL_FILES`, `_DIR`,
`_DATADIR`), remote packages use `_REMOTE_*` variables. This keeps them
distinct from normally-installed packages and signals to
`rosidl_generate_remote_interfaces()` that a sub-build is needed. The
`_REMOTE_INTERFACE_FILES` list may contain `.msg` files (not just `.idl`) —
`rosidl_adapter` handles the conversion during the sub-build.

**Testing**: tested as part of Checkpoint 2 (the fetch is only useful when
paired with generation).

**Deliverables**:
- `rosidl_cmake/cmake/rosidl_fetch_remote_interfaces.cmake`
- Modify `rosidl_cmake/rosidl_cmake-extras.cmake` to include the new module

> **Checkpoint**: Committed together with Checkpoint 2 below.

## Checkpoint 2 (merged above): Generate Foreign Package Types Locally

When a package is fetched remotely, the user's build needs to generate C/C++
code for those foreign types (since there's no installed library to link against).

**Approach**: Add a CMake function `rosidl_generate_remote_interfaces()` that, for
each remotely-fetched package, invokes the standard generation pipeline to
produce the type libraries.

**New file**: `rosidl_cmake/cmake/rosidl_generate_remote_interfaces.cmake`

```cmake
rosidl_generate_remote_interfaces(
  <target_prefix>
  REMOTE_PACKAGES pkg1 pkg2 ...
)
```

For each `REMOTE_PACKAGES` entry that was fetched (not found locally), this:
1. Calls `rosidl_generate_interfaces()` with the fetched IDL files, using the
   foreign package's name as the target name
2. Uses `SKIP_INSTALL` and `SKIP_GROUP_MEMBERSHIP_CHECK` since these aren't
   being installed as a standalone package
3. Collects the generated library targets and makes them available for linking

**Challenge**: `rosidl_generate_interfaces()` uses `${PROJECT_NAME}` in several
places for naming the output path and visibility control macros. The generated
code for `std_msgs` must use `std_msgs` as the package name, not the user's
project name. Two approaches:

- **Option A**: Wrap the call in a scoped block that temporarily overrides
  `PROJECT_NAME`. CMake's `block(SCOPE_FOR VARIABLES)` (CMake 3.25+) could do
  this, or use a subdirectory with its own `project()` call.
- **Option B**: Use a generated `CMakeLists.txt` in a subdirectory under the
  build tree that calls `project(std_msgs)` then `rosidl_generate_interfaces()`.
  Add via `add_subdirectory()`.

**Try Option B first** — it fully isolates the foreign package generation in its
own CMake project scope. The generated `CMakeLists.txt` is written at configure
time:

```cmake
# Pseudocode for the generated sub-CMakeLists.txt
cmake_minimum_required(VERSION 3.20)
project(moveit_msgs)  # <-- foreign package name
find_package(ament_cmake REQUIRED)
find_package(rosidl_default_generators REQUIRED)
# ... find_package for each interface dependency ...
rosidl_generate_interfaces(${PROJECT_NAME}
  # .msg files use base:relative tuple format since they're not relative
  # to CMAKE_CURRENT_SOURCE_DIR — they live in the clone directory
  "${clone_dir}:msg/MoveItErrorCodes.msg"
  "${clone_dir}:msg/..."
  DEPENDENCIES ${deps}
  SKIP_INSTALL
  SKIP_GROUP_MEMBERSHIP_CHECK
)
ament_package()  # may be needed for generator extensions to fire
```

**Risks / unknowns** (to validate early):

1. `add_subdirectory()` with a generated CMakeLists.txt may interact poorly
   with colcon's build isolation or ament's package hook system. If this
   proves problematic, fall back to **Option A** using CMake 3.25+
   `block(SCOPE_FOR VARIABLES)` to temporarily override `PROJECT_NAME`
   within the parent build.

2. `rosidl_generate_interfaces` calls `_rosidl_cmake_register_package_hook()`
   and `ament_execute_extensions("rosidl_generate_idl_interfaces")`. The
   generators (C, C++, typesupport, type_description) must be found before
   this point. Using `find_package(rosidl_default_generators REQUIRED)` should
   pull them all in, but verify it works in the sub-build context.

3. `rosidl_generate_interfaces` may need `ament_package()` called after it
   for the registered hooks to fire. Or it may work without it because the
   extensions are executed inline (not deferred). Test this first.

4. The generated targets/libraries from the sub-build are visible to the
   parent build via `add_subdirectory()`, but the include paths and link
   targets may need manual plumbing. Verify that a target in the parent can
   `#include` and link against the sub-build's generated libraries.

### Concrete test: moveit_msgs

The test target for Checkpoints 1+2 is **moveit_msgs** from
`https://github.com/moveit/moveit_msgs.git` (branch `ros2`).

This is a real-world ROS package with `.msg`/`.srv`/`.action` files and a
`package.xml`. It exercises:
- Cloning from a real GitHub repo
- Parsing `package.xml` for dependencies
- Handling `.msg` files (rosidl_adapter conversion during the sub-build)
- The `find_package()` fallback for installed deps

**Dependency situation** (on a standard rolling desktop install):

| Package | Installed? |
|---------|-----------|
| geometry_msgs | yes |
| std_msgs | yes |
| sensor_msgs | yes |
| shape_msgs | yes |
| trajectory_msgs | yes |
| action_msgs | yes |
| service_msgs | yes |
| object_recognition_msgs | **no** (available in apt: `ros-rolling-object-recognition-msgs`) |
| octomap_msgs | **no** (available in apt: `ros-rolling-octomap-msgs`) |

For the initial test, install the two missing deps via apt so we can validate
the full pipeline without also needing recursive remote generation. Recursive
remote generation of transitive deps is a follow-on enhancement.

**Test package**: `~/Workspaces/rosidl_remote_ws/src/rosidl_remote_interface_tests/`

```cmake
project(rosidl_remote_interface_tests)
find_package(ament_cmake REQUIRED)
find_package(rosidl_cmake REQUIRED)

rosidl_fetch_remote_interfaces(
  GIT_URL "https://github.com/moveit/moveit_msgs.git"
  GIT_TAG ros2
  PACKAGES moveit_msgs
)

rosidl_generate_remote_interfaces(${PROJECT_NAME}_remote
  REMOTE_PACKAGES moveit_msgs
)
```

**Success criteria**:
- CMake configure completes without error
- The sub-build generates C/C++ headers for moveit_msgs types
- A trivial `main.cpp` that `#include`s a generated moveit_msgs header compiles
  and links successfully

**Testing**:
```bash
# Install missing deps first
sudo apt install ros-rolling-object-recognition-msgs ros-rolling-octomap-msgs
# Build
colcon build --packages-select rosidl_remote_interface_tests
```

**Deliverables**:
- `rosidl_cmake/cmake/rosidl_fetch_remote_interfaces.cmake`
- `rosidl_cmake/cmake/rosidl_generate_remote_interfaces.cmake`
- Modify `rosidl_cmake/rosidl_cmake-extras.cmake` to include both new modules
- `rosidl_remote_interface_tests/` test package with moveit_msgs fetch + build

> **Checkpoint**: Commit and wait for user review. This is the most architecturally
> significant step — the sub-build approach and real-repo fetching need validation.

### Implementation Notes (Checkpoints 1+2)

Deviations from plan during implementation:

1. **`ament_package()` not needed in sub-build**: The generators fire inline via
   `ament_execute_extensions("rosidl_generate_idl_interfaces")` inside
   `rosidl_generate_interfaces()`. No deferred hooks needed, so `ament_package()`
   (and its required `package.xml`) are omitted from the generated sub-CMakeLists.

2. **CMake scope propagation**: `_rosidl_fetch_resolve_package()` sets variables
   via `PARENT_SCOPE`, which only reaches `rosidl_fetch_remote_interfaces()`'s
   scope. An explicit re-export loop in `rosidl_fetch_remote_interfaces()`
   propagates `_FOUND`, `_REMOTE_IDL_DIR`, `_REMOTE_INTERFACE_FILES`, and
   `_REMOTE_DEPENDENCIES` to the caller's scope.

3. **INTERFACE library for linking**: The umbrella target created by
   `rosidl_generate_remote_interfaces()` is an `INTERFACE` library (not a
   `CUSTOM` target) so consumers can `target_link_libraries()` against it.
   It links the `__rosidl_generator_cpp`, `__rosidl_typesupport_cpp`, and
   `__rosidl_generator_c` targets from each generated package.

4. **Topological sort**: Implemented as documented, handles the case where
   multiple remote packages depend on each other.

5. **Risk items resolved**:
   - Risk 1 (add_subdirectory interaction): Works correctly with colcon.
   - Risk 2 (find_package in sub-build): `find_package(rosidl_default_generators)`
     pulls in all generators correctly.
   - Risk 3 (ament_package needed?): Not needed — generators fire inline.
   - Risk 4 (include/link plumbing): Works automatically via
     `add_subdirectory()` target visibility + INTERFACE library linking.

6. **Python 3.10 vs 3.12**: The build environment has a uv-installed Python 3.10
   that lacks `catkin_pkg`. Builds must pass `-DPython3_EXECUTABLE=/usr/bin/python3`
   to use the system Python 3.12. This is an environment issue, not a code issue.

---

## Checkpoint 3: TypeAdapter Generator Package (C++)

**New package**: `rosidl_generator_type_adapter/`

Structure mirrors existing generators:
```
rosidl_generator_type_adapter/
  CMakeLists.txt
  package.xml
  setup.cfg
  cmake/
    register_type_adapter.cmake
    rosidl_generator_type_adapter_generate_interfaces.cmake
  rosidl_generator_type_adapter/
    __init__.py
    cli.py
  resource/
    msg__type_adapter.hpp.em
    srv__type_adapter.hpp.em   # future: services not supported by rclcpp TypeAdapter yet
```

**Generator logic** (`__init__.py`):

```python
def generate_type_adapter(generator_arguments_file, adapter_mapping):
    """
    For each (native_type, ros_type) pair in adapter_mapping:
      1. Parse the ROS type's IDL to get field names and types
      2. For each field:
         - If BasicType or string: emit direct assignment
         - If NamespacedType: emit recursive TypeAdapter::convert call
         - If Array/Sequence of NamespacedType: emit loop with recursive convert
         - If Array/Sequence of BasicType: emit direct copy/assign
      3. Emit the template specialization
    """
```

**Template** (`msg__type_adapter.hpp.em`) — generates per ROS message type that
has a mapping entry:

```cpp
// Auto-generated TypeAdapter for @(native_type) <-> @(ros_type_cpp)
#include "rclcpp/type_adapter.hpp"
#include "@(native_header)"
#include "@(ros_type_header)"

template<>
struct rclcpp::TypeAdapter<@(native_type), @(ros_type_cpp)>
{
  using is_specialized = std::true_type;
  using custom_type = @(native_type);
  using ros_message_type = @(ros_type_cpp);

  static void convert_to_ros_message(const custom_type & src, ros_message_type & dst)
  {
@[for field in fields]@
@[  if field.is_primitive]@
    dst.@(field.name) = src.@(field.name);
@[  elif field.is_namespaced]@
    rclcpp::TypeAdapter<@(field.native_cpp_type), @(field.ros_cpp_type)>
      ::convert_to_ros_message(src.@(field.name), dst.@(field.name));
@[  elif field.is_sequence_of_namespaced]@
    dst.@(field.name).resize(src.@(field.name).size());
    for (size_t i = 0; i < src.@(field.name).size(); ++i) {
      rclcpp::TypeAdapter<@(field.native_elem_cpp_type), @(field.ros_elem_cpp_type)>
        ::convert_to_ros_message(src.@(field.name)[i], dst.@(field.name)[i]);
    }
@[  end if]@
@[end for]@
  }

  static void convert_to_custom(const ros_message_type & src, custom_type & dst)
  {
    // ... mirror of above ...
  }
};
```

**CMake integration**: The generator registers as an extension of
`rosidl_generate_idl_interfaces` like the existing generators. However, it
also needs the adapter mapping YAML as additional input. The CMake function:

```cmake
rosidl_generate_type_adapters(
  <target>
  ADAPTER_MAPPING_FILE "type_adapters.yaml"
)
```

reads the YAML, passes it to the Python generator as an additional argument in
the JSON arguments file.

**Testing**:
- Create a test package with:
  - A simple native C++ struct (`struct MyString { std::string data; }`)
  - A mapping to `std_msgs/msg/String`
  - A test that instantiates the adapter and round-trips a value through
    `convert_to_ros_message` + `convert_to_custom`
- Test compilation of the generated adapter header
- Test round-trip via direct `convert_to_ros_message` / `convert_to_custom`
  calls (no rclcpp pub/sub integration in V1 — just verify the adapter
  specialization compiles and converts correctly)
- Run with: `colcon test --packages-select rosidl_generator_type_adapter`

**Deliverables**:
- Full `rosidl_generator_type_adapter/` package
- C++ template for message adapters
- Test package with round-trip test

> **Checkpoint**: Commit and wait for user review. Verify generated adapter
> compiles and conversion logic is correct.

---

## Checkpoint 4: Python Converter Generation [IMPLEMENTED]

Add Python converter output to the same `rosidl_generator_type_adapter` package.

**New template**: `resource/msg__type_adapter.py.em`

Generates per type pair:
```python
# Auto-generated converter for @(native_module).@(native_class) <-> @(ros_module)
from @(ros_import_path) import @(ros_class) as _RosType

def to_ros(src: '@(native_module).@(native_class)') -> _RosType:
    dst = _RosType()
@[for field in fields]@
@[  if field.is_primitive]@
    dst.@(field.name) = src.@(field.name)
@[  elif field.is_namespaced]@
    dst.@(field.name) = @(field.ros_subconverter_module).to_ros(src.@(field.name))
@[  end if]@
@[end for]@
    return dst

def from_ros(src: _RosType) -> '@(native_module).@(native_class)':
    from @(native_module) import @(native_class)
    dst = @(native_class)()
    # ... mirror of above ...
    return dst
```

**Extended mapping format** for Python:
```yaml
adapters:
  - native_type: my_app::Header          # C++ type
    native_header: my_app/header.hpp      # C++ header
    native_py_type: my_app.Header         # Python type
    native_py_module: my_app              # Python import path
    ros_type: std_msgs/msg/Header
```

**Testing**:
- pytest that imports the generated module, creates a native Python object,
  round-trips through `to_ros()` / `from_ros()`, and asserts field equality
- Run with: `colcon test --packages-select rosidl_generator_type_adapter`

**Deliverables**:
- Python empy template
- Extended YAML parsing for Python type info
- pytest round-trip test

> **Checkpoint**: Commit and wait for user review.

---

## Checkpoint 5: Integration Test — End-to-End [IMPLEMENTED]

Extend `rosidl_remote_interface_tests/` (created in Checkpoint 2 for
moveit_msgs) to exercise the full pipeline including TypeAdapter generation.

```
rosidl_remote_interface_tests/
  CMakeLists.txt
  package.xml
  type_adapters.yaml
  include/
    test_types/robot_state.hpp    # native C++ types adapting moveit_msgs
  src/
    test_types/__init__.py        # native Python types
  test/
    test_cpp_adapter.cpp          # C++ round-trip tests
    test_py_adapter.py            # Python round-trip tests
```

The CMakeLists.txt extends the Checkpoint 2 test:
```cmake
project(rosidl_remote_interface_tests)
find_package(ament_cmake REQUIRED)
find_package(rosidl_cmake REQUIRED)

# Fetch moveit_msgs from GitHub
rosidl_fetch_remote_interfaces(
  GIT_URL "https://github.com/moveit/moveit_msgs.git"
  GIT_TAG ros2
  PACKAGES moveit_msgs
)

# Generate the foreign types locally
rosidl_generate_remote_interfaces(${PROJECT_NAME}_remote
  REMOTE_PACKAGES moveit_msgs
)

# Generate type adapters for selected moveit_msgs types
rosidl_generate_type_adapters(${PROJECT_NAME}_adapters
  ADAPTER_MAPPING_FILE "${CMAKE_CURRENT_SOURCE_DIR}/type_adapters.yaml"
)

# Tests link against generated foreign types + adapters
```

**Testing**:
- `colcon build --packages-select rosidl_remote_interface_tests`
- `colcon test --packages-select rosidl_remote_interface_tests`
- Verify: remote fetch, foreign type generation, adapter generation,
  C++ round-trip, Python round-trip

**Deliverables**:
- Extended `rosidl_remote_interface_tests/` package with adapter tests
- Passing integration tests

> **Checkpoint**: Commit and wait for user review. Full feature demo.

---

## Testing Strategy

Each checkpoint has its own testable deliverable. The test progression is:

1. **Checkpoints 1+2**: End-to-end fetch + build test with moveit_msgs (does
   cloning, dep parsing, sub-build generation, and compilation work?)
3. **Checkpoint 3**: gtest (do C++ adapters convert correctly?)
4. **Checkpoint 4**: pytest (do Python converters work?)
5. **Checkpoint 5**: Integration (does everything compose?)

All checkpoints can be tested automatically by Claude within the development
environment.

### Environment setup

The user must launch Claude from a shell with `/opt/ros/rolling/setup.bash`
sourced (or equivalent). Verify by checking that `$ROS_DISTRO` is set and
`cmake --find-package -DNAME=ament_cmake ...` succeeds. If the environment is
not sourced, stop and ask the user rather than attempting workarounds.

Available in `/opt/ros/rolling/`: `ament_cmake`, `rosidl_cmake`,
`rosidl_generator_c/cpp`, `rosidl_runtime_c/cpp`, `rclcpp`, `rcl`, `rmw`,
`std_msgs`, `builtin_interfaces`, `ament_cmake_gtest`. Note:
`test_interface_files` is **not** installed — tests should use `std_msgs` and
`builtin_interfaces` IDL files from the rolling install or from the mock
registry fixture.

### Workspace layout

Test builds use a colcon workspace at `~/Workspaces/rosidl_remote_ws/`. The
workspace layout is set up by the user. Test packages (Checkpoints 1-2
configure-time tests, Checkpoint 5 integration tests) live under
`~/Workspaces/rosidl_remote_ws/src/`.

```
~/Workspaces/rosidl_remote_ws/
  src/
    rosidl/  (this repo)
    rosidl_remote_interface_tests/  (Checkpoint 5 integration test package)
  build/
  install/
  log/
```

### How to run tests

**Checkpoints 1-2** (CMake-level tests): Create a minimal test project under
the workspace, configure with `colcon build --packages-select <test_pkg>`, and
inspect cmake output + build artifacts.

**Checkpoints 3-5** (gtest / pytest / integration): `colcon build` then
`colcon test --packages-select <pkg> && colcon test-result --verbose`.

**Python unit tests** (generator logic): Can run standalone with
`python3 -m pytest` — no ROS env required for testing YAML parsing, field
mapping logic, or template rendering in isolation.

