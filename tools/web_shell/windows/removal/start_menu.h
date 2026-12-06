#ifndef BRANESPACE_WINDOWS_START_MENU_H
#define BRANESPACE_WINDOWS_START_MENU_H

#include <windows.h>

int bw_start_menu_preflight(const wchar_t *application);
int bw_start_menu_publish(const wchar_t *application);
int bw_start_menu_remove(const wchar_t *application);

int bw_start_menu_preflight_in(const wchar_t *programs_directory, const wchar_t *application);
int bw_start_menu_publish_in(const wchar_t *programs_directory, const wchar_t *application);
int bw_start_menu_remove_in(const wchar_t *programs_directory, const wchar_t *application);

#endif
