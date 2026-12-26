radio.zip: manifest radio.py stations.json txt_snd_cat web.py icon.png
	rm -f $@
	zip $@ $^


ifndef FTC_BUILDROOT
FTC_BUILDROOT = $(HOME)/src/ft/ftcommunity-TXT/output/build/rootfs/host
endif

ARM_CC=$(firstword $(wildcard $(FTC_BUILDROOT)/usr/bin/arm-*-gnueabihf-gcc $(FTC_BUILDROOT)/bin/arm-*-gnueabihf-gcc))

SRC = txt_snd_cat.c
CFLAGS = -O2
BIN = txt_snd_cat

all: $(BIN)

$(BIN): $(SRC)
ifeq ($(ARM_CC),)
	$(error "arm-linux-gnueabihf-gcc not found under $(FTC_BUILDROOT). Please point FTC_BUILDROOT to the ftcommunity-TXT host toolchain directory")
endif
	$(ARM_CC) $(CFLAGS) $(SRC) -o $@

clean:
	rm -rf *~ cache
