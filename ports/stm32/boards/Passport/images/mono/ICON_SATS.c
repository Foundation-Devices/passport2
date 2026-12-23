// SPDX-FileCopyrightText: © 2022 Foundation Devices, Inc. <hello@foundation.xyz>
// SPDX-License-Identifier: GPL-3.0-or-later
//

#ifdef LV_LVGL_H_INCLUDE_SIMPLE
#include "lvgl.h"
#else
#include "lvgl/lvgl.h"
#endif

#ifndef LV_ATTRIBUTE_MEM_ALIGN
#define LV_ATTRIBUTE_MEM_ALIGN
#endif
#ifndef LV_ATTRIBUTE_IMG_ICON_SATS
#define LV_ATTRIBUTE_IMG_ICON_SATS
#endif
const LV_ATTRIBUTE_MEM_ALIGN LV_ATTRIBUTE_IMG_ICON_SATS uint8_t ICON_SATS_map[] = {
  0x00, 0x00, 0x00, 0x00, 	/*Color of index 0*/
  0xff, 0xff, 0xff, 0xff, 	/*Color of index 1*/

  0x00, 0x00, 
  0x00, 0x00, 
  0x06, 0x00, 
  0x06, 0x00, 
  0x06, 0x00, 
  0x00, 0x00, 
  0x3f, 0xc0, 
  0x00, 0x00, 
  0x3f, 0xc0, 
  0x00, 0x00, 
  0x3f, 0xc0, 
  0x00, 0x00, 
  0x06, 0x00, 
  0x06, 0x00, 
  0x00, 0x00, 
  0x00, 0x00, 
  0x00, 0x00, 
};

const lv_img_dsc_t ICON_SATS = {
  .header.cf = LV_IMG_CF_INDEXED_1BIT,
  .header.always_zero = 0,
  .header.reserved = 0,
  .header.w = 12,
  .header.h = 17,
  .data_size = 43,
  .data = ICON_SATS_map,
};
