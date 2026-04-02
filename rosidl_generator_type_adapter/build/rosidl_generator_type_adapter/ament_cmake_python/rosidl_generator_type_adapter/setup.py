from setuptools import find_packages
from setuptools import setup

setup(
    name='rosidl_generator_type_adapter',
    version='0.0.1',
    packages=find_packages(
        include=('rosidl_generator_type_adapter', 'rosidl_generator_type_adapter.*')),
)
