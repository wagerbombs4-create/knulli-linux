################################################################################
#
# switchfin
#
################################################################################

# v1.0.1
SWITCHFIN_VERSION = 30ad2bfc082065a40a2187b69cc1f8cb0adb71fd
SWITCHFIN_SITE = https://github.com/dragonflylee/switchfin.git
SWITCHFIN_SITE_METHOD = git
SWITCHFIN_GIT_SUBMODULES = YES
SWITCHFIN_LICENSE = Apache-2.0
SWITCHFIN_LICENSE_FILES = LICENSE
SWITCHFIN_SUPPORTS_IN_SOURCE_BUILD = NO

# Button icons that match the labels on TrimUI handhelds
SWITCHFIN_ICONS_VERSION = eb6180f74b818461242295a702424d3c9a5f346d
SWITCHFIN_EXTRA_DOWNLOADS = https://raw.githubusercontent.com/dragonflylee/trimui-port/$(SWITCHFIN_ICONS_VERSION)/trimui.ttf

SWITCHFIN_DEPENDENCIES = host-pkgconf ca-certificates ffmpeg libcurl libgles mpv sdl2 webp

# TRIMUI selects the handheld defaults (stereo audio, A/B and X/Y swapped).
# The two version values come from git upstream, which the source archive lacks.
SWITCHFIN_CONF_OPTS = \
	-DCMAKE_BUILD_TYPE=Release \
	-DCMAKE_CXX_FLAGS="$(TARGET_CXXFLAGS) -DTRIMUI" \
	-DPLATFORM_DESKTOP=ON \
	-DCUSTOM_RESOURCES_DIR=/usr/share/switchfin \
	-DUSE_SYSTEM_CURL=ON \
	-DUSE_SYSTEM_SDL2=ON \
	-DUSE_SDL2=ON \
	-DUSE_GLES3=ON \
	-DGIT_TAG_SHORT=$(shell echo $(SWITCHFIN_VERSION) | cut -c1-7) \
	-DVERSION_BUILD=0

# Buildroot only builds the mpv player; Switchfin links to libmpv.
ifeq ($(BR2_PACKAGE_SWITCHFIN),y)
MPV_CONF_OPTS += -Dlibmpv=true
endif

define SWITCHFIN_INSTALL_TARGET_CMDS
	$(INSTALL) -D -m 0755 $(SWITCHFIN_BUILDDIR)/Switchfin $(TARGET_DIR)/usr/bin/switchfin
	mkdir -p $(TARGET_DIR)/usr/share/switchfin
	cp -r $(@D)/resources $(TARGET_DIR)/usr/share/switchfin/
	rm -f $(TARGET_DIR)/usr/share/switchfin/resources/font/keymap_*.ttf
	$(INSTALL) -m 0644 $(SWITCHFIN_DL_DIR)/trimui.ttf \
		$(TARGET_DIR)/usr/share/switchfin/resources/font/switch_icons.ttf
	ln -sf /etc/ssl/certs/ca-certificates.crt \
		$(TARGET_DIR)/usr/share/switchfin/resources/cacert.pem
	$(INSTALL) -D -m 0755 $(SWITCHFIN_PKGDIR)/Switchfin.sh \
		$(TARGET_DIR)/usr/share/knulli/datainit/roms/ports/Switchfin.sh
	$(INSTALL) -D -m 0644 $(SWITCHFIN_PKGDIR)/gamelist.xml \
		$(TARGET_DIR)/usr/share/knulli/datainit/roms/ports/gamelist.xml
	$(INSTALL) -D -m 0644 -t $(TARGET_DIR)/usr/share/knulli/datainit/roms/ports/images \
		$(SWITCHFIN_PKGDIR)/Switchfin-image.png $(SWITCHFIN_PKGDIR)/Switchfin-thumb.png
endef

$(eval $(cmake-package))
