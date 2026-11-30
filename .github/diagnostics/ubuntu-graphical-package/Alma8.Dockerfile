FROM docker.io/library/almalinux@sha256:974135fa35c47f8406ae9f81e8479fe0c372bdd64244a48770848466ceb694ce
RUN dnf -y --setopt=gpgcheck=1 install epel-release \
    && dnf -y --setopt=gpgcheck=1 --enablerepo=powertools install \
       binutils diffutils file findutils fontconfig-devel freetype-devel gcc gcc-c++ git glibc-devel \
       gzip libX11-devel libXext-devel libXft-devel libXrender-devel make patchelf pkgconf-pkg-config \
       procps-ng tar which zlib-devel zstd \
    && rpm -qa --qf '%{NAME}-%{VERSION}-%{RELEASE}.%{ARCH}\n' | sort > /usr/share/brane-rd-rpms.txt \
    && dnf clean all
