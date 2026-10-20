#ifndef BRANESPACE_PACKAGE_RETIREMENT_OWNERS_H
#define BRANESPACE_PACKAGE_RETIREMENT_OWNERS_H
#ifdef __cplusplus
extern "C" {
#endif
/* Prepare every ordinary-account owner before any retirement. The native
 * file-removal guard must still freeze a fresh empty inventory afterward. */
int branespace_package_retire_owners(const char *application, const char *operation);
/* Private root-owned helper outside the application; never loads Python as root
 * or replaces/removes files. The caller still owns the final empty-inventory guard. */
int branespace_package_retirement_command(int argc, char **argv);
#ifdef __cplusplus
}
#endif
#endif
