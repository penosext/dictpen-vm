#!/bin/sh
# These firmwares store a portrait RGB565 frame with right-side padding.
# Bind a converted frame only for the known file. The original stays in the firmware.
(
    # The A7P desktop adds 13 rows on each side of the original 240-row display.
    case "$PACK:$PANEL" in
        a6pro:560x170)
            pitch=192; top=0
            expected=5c2a9c8db36e04a3c3bc2b479389caf30528e8d456246e87acb9725228a4ee24 ;;
        a7p:1020x266)
            pitch=256; top=13
            expected=f4910f39cf622ed516cf5bee411b4d18af2070d3e1a7e493c15e080a55c392d1 ;;
        a7pro:640x172)
            pitch=192; top=0
            expected=dd7e1ebf438232b9687df3f08364464cb71e94cd3f09c7360d9b3ae65fbfe23a ;;
        *) exit 0 ;;
    esac
    width=${PANEL%x*}
    height=${PANEL#*x}
    source_logo="$TARGET/etc/miniapp/resources/youdao_startup_logo.bmp"
    [ -f "$source_logo" ] && [ ! -L "$source_logo" ] && [ -x "$TARGET/usr/bin/perl" ] || exit 0
    digest=$(sha256sum "$source_logo") || exit 0
    [ "${digest%% *}" = "$expected" ] || exit 0
    [ -d "$TARGET/dev" ] && [ ! -L "$TARGET/dev" ] || exit 0
    mount --bind /dev "$TARGET/dev" || exit 0
    trap 'umount "$TARGET/dev"' EXIT
    converted=$(mktemp /tmp/vm-startup.XXXXXX) || exit 0
    if chroot "$TARGET" /usr/bin/perl -e '
        my ($w, $h, $pitch, $top) = @ARGV;
        my $raw = do { local $/; <STDIN> };
        die unless length($raw) == $pitch * $w * 2;
        my $out = "\0" x ($w * $h * 4);
        # Skip black spans in the source, then rotate only the visible columns.
        while ($raw =~ /[^\0]/g) {
            my $i = int((pos($raw) - 1) / 2);
            pos($raw) = 2 * $i + 2;
            my ($x, $y) = ($i % $pitch, int($i / $pitch));
            next if $x >= $h - 2*$top;
            my $p = unpack("v", substr($raw, 2*$i, 2));
            my ($r,$g,$b) = ($p >> 11, ($p >> 5) & 63, $p & 31);
            substr($out, 4*(($x+$top)*$w + $w-1-$y), 4) = pack("C4",
                ($r << 3) | ($r >> 2), ($g << 2) | ($g >> 4), ($b << 3) | ($b >> 2), 0);
        }
        print $out or die;
    ' "$width" "$height" "$pitch" "$top" < "$source_logo" > "$converted" &&
        [ "$(stat -c %s "$converted")" = "$((width * height * 4))" ] &&
        chmod 644 "$converted" && mount --bind "$converted" "$source_logo"; then
        echo "$PACK: applied $PANEL startup frame"
    else
        echo "$PACK: using original startup frame" >&2
    fi
    rm -f "$converted"
)
