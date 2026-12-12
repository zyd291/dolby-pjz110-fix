/* 一加 15（PLK110，Android 17）的 libmediaplayerservice.so：2a011098…
   可执行段 0x7c000+0x103750=0x17f750，0x17f750..0x180000 是 0x8b0 字节全零空白。
   property_get_int32 的 GOT/PLT 桩在本库是 0x17d830（PJZ110 的 d451f370 是 0x17c650）。 */
ENTRY(nuplayer_spat)
SECTIONS
{
    . = 0x17f750;
    .text : { *(.text) }
    /DISCARD/ : { *(.comment) *(.note .note.*) *(.data .bss) }
}
property_get_int32 = 0x17d830;
