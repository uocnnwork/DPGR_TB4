from setuptools import find_packages, setup

package_name = 'dpgr_tb4'

setup(
    name=package_name,
    version='0.1.0',
    packages=find_packages(exclude=['tests']),
    data_files=[
        ('share/ament_index/resource_index/packages', ['resource/' + package_name]),
        ('share/' + package_name, ['package.xml']),
        ('share/' + package_name + '/config',
         ['config/robots.yaml', 'config/arena.yaml', 'config/runtime.yaml']),
        ('share/' + package_name + '/launch', ['launch/dpgr.launch.py']),
    ],
    install_requires=['setuptools', 'PyYAML'],
    zip_safe=True,
    maintainer='DPGR experiment team',
    maintainer_email='maintainer@example.invalid',
    description='Distributed WFD clustering and image-demand experiment agent.',
    license='Apache-2.0',
    entry_points={'console_scripts': [
        'dpgr_agent = dpgr_tb4.agent:main',
        'dpgr_ops = dpgr_tb4.ops:main',
    ]},
)
