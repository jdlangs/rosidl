cmake_minimum_required(VERSION 3.20)
project(rosidl_generator_type_adapter)

find_package(ament_cmake REQUIRED)
find_package(ament_cmake_python REQUIRED)

ament_python_install_package(${PROJECT_NAME})

# Install CMake modules
install(
  DIRECTORY cmake
  DESTINATION share/${PROJECT_NAME}
)

# Install templates
set(rosidl_generator_type_adapter_TEMPLATE_DIR
  "${CMAKE_INSTALL_PREFIX}/share/${PROJECT_NAME}/resource")
install(
  DIRECTORY resource
  DESTINATION share/${PROJECT_NAME}
)

if(BUILD_TESTING)
  find_package(ament_cmake_pytest REQUIRED)
  ament_add_pytest_test(test_generator
    test/test_generator.py
    WORKING_DIRECTORY "${CMAKE_CURRENT_SOURCE_DIR}"
  )
endif()

ament_package(
  CONFIG_EXTRAS "rosidl_generator_type_adapter-extras.cmake"
)
