# Pinned Point-LIO (Unitree L2 fork) environment for piScan offline maps.
# Upstream: unitreerobotics/point_lio_unilidar (GPL-2.0) — run as an external
# container only. Build: docker build --platform linux/amd64 \
#   -t piscan-lio:noetic mac/lio
FROM ros:noetic-ros-base-focal

ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update && apt-get install -y --no-install-recommends \
      git cmake build-essential libeigen3-dev libpcl-dev python3-dev \
      ros-noetic-pcl-ros ros-noetic-pcl-conversions ros-noetic-tf \
      ros-noetic-eigen-conversions ros-noetic-rosbag python3-rosbag \
      python3-roslz4 ca-certificates \
    && rm -rf /var/lib/apt/lists/*

ARG POINT_LIO_COMMIT=18ed5976d8fab2bd8a5148c26a40692bd3c0dc91
RUN git clone https://github.com/unitreerobotics/point_lio_unilidar.git /opt/lio/src/point_lio_unilidar \
    && git -C /opt/lio/src/point_lio_unilidar checkout "${POINT_LIO_COMMIT}" \
    && sed -i 's/SET(CMAKE_BUILD_TYPE "Debug")/SET(CMAKE_BUILD_TYPE "Release")/' \
         /opt/lio/src/point_lio_unilidar/CMakeLists.txt \
    && ln -s /opt/ros/noetic/share/catkin/cmake/toplevel.cmake /opt/lio/src/CMakeLists.txt \
    && bash -lc 'source /opt/ros/noetic/setup.bash && cd /opt/lio && catkin_make -j4'

COPY entrypoint.sh /opt/lio-entrypoint.sh
RUN chmod +x /opt/lio-entrypoint.sh
ENV ROS_ROOT=/opt/ros/noetic
WORKDIR /opt/lio
ENTRYPOINT ["/bin/bash", "/opt/lio-entrypoint.sh"]
