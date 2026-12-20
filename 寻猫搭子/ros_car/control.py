"""Run the local ROS 2 Jazzy drive stack. No device or transport is opened here."""

import os
from pathlib import Path
import signal
import subprocess
import sys
import time


CONFIG = Path(__file__).with_name("controller.yaml")
JOINTS = ("right_rear", "left_rear", "right_front", "left_front")


def robot_description():
    # Only the lateral separation enters the differential drive kinematics.
    # The longitudinal offsets are schematic, for the wheel transforms only.
    links, interfaces = [], []
    for name in JOINTS:
        x = -0.065 if name.endswith("rear") else 0.065
        y = -0.0875 if name.startswith("right") else 0.0875
        links.append(f"""
          <link name="{name}_link"/>
          <joint name="{name}" type="continuous">
            <parent link="base_link"/>
            <child link="{name}_link"/>
            <origin xyz="{x} {y} 0"/>
            <axis xyz="0 1 0"/>
          </joint>""")
        interfaces.append(f"""
          <joint name="{name}">
            <command_interface name="velocity"/>
            <state_interface name="position"><param name="initial_value">0.0</param></state_interface>
            <state_interface name="velocity"><param name="initial_value">0.0</param></state_interface>
          </joint>""")
    # Negative threshold keeps publishing even at a steady setpoint or stop.
    return f"""<robot name="songguo">
        <link name="base_link"/>
        {''.join(links)}
        <ros2_control name="SongguoWheels" type="system">
          <hardware>
            <plugin>topic_based_ros2_control/TopicBasedSystem</plugin>
            <param name="joint_states_topic">/songguo/joint_feedback</param>
            <param name="joint_commands_topic">/songguo/joint_commands</param>
            <param name="trigger_joint_command_threshold">-1</param>
          </hardware>
          {''.join(interfaces)}
        </ros2_control>
    </robot>"""


def _stop(children):
    for child in reversed(children):
        if child.poll() is None:
            child.terminate()
    deadline = time.monotonic() + 2
    for child in reversed(children):
        try:
            child.wait(timeout=max(0, deadline - time.monotonic()))
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait()


def main():
    from ament_index_python.packages import get_package_prefix

    stopping = False
    parent = os.getppid()
    children = []

    def request_stop(*_):
        nonlocal stopping
        stopping = True

    signal.signal(signal.SIGTERM, request_stop)
    signal.signal(signal.SIGINT, request_stop)

    def start(*argv):
        child = subprocess.Popen(argv)
        children.append(child)
        return child

    def lib(package):
        return Path(get_package_prefix(package)) / "lib" / package

    try:
        manager = lib("controller_manager")
        description = " ".join(robot_description().split())
        publisher = start(lib("robot_state_publisher") / "robot_state_publisher",
                          "--ros-args", "-p", "robot_description:=" + description,
                          "-r", "joint_states:=/songguo/joint_feedback")
        controller = start(manager / "ros2_control_node", "--ros-args", "--params-file", CONFIG)
        # On the first macOS launch, loading the native ROS plugins can take
        # tens of seconds. This startup budget does not change cmd_vel_timeout.
        spawner = start(sys.executable, manager / "spawner", "songguo_drive",
                        "-c", "/controller_manager", "-p", CONFIG,
                        "--controller-manager-timeout", "60", "--service-call-timeout", "20")
        deadline = time.monotonic() + 90
        while not stopping and os.getppid() == parent:
            for node in (publisher, controller):
                if node.poll() is not None:
                    raise RuntimeError(f"{node.args[0]} exited ({node.returncode})")
            if spawner is not None:
                code = spawner.poll()
                if code == 0:
                    print("songguo_drive active", flush=True)
                    spawner = None
                elif code is not None:
                    raise RuntimeError(f"songguo_drive spawner failed ({code})")
                elif time.monotonic() >= deadline:
                    raise RuntimeError("songguo_drive activation timed out")
            time.sleep(0.05)
        return 0
    except (OSError, RuntimeError) as exc:
        print(f"ros_car.control: {exc}", file=sys.stderr, flush=True)
        return 1
    finally:
        _stop(children)


if __name__ == "__main__":
    sys.exit(main())
