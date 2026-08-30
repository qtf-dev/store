#ifndef LOGGER_H
#define LOGGER_H

#ifdef __cplusplus
extern "C" {
#endif

#include <stddef.h>
#include <stdint.h>

#include "logger_port.h"

#ifndef LOG_MAX_CHANNELS
#define LOG_MAX_CHANNELS 8U
#endif

#ifndef LOG_MAX_LEN
#define LOG_MAX_LEN 128U
#endif

#ifndef LOG_PLOT_MAX_POINTS
#define LOG_PLOT_MAX_POINTS 16U
#endif

/**
 * @brief 日志等级。
 */
typedef enum
{
    LOG_LEVEL_DEBUG = 0,
    LOG_LEVEL_INFO,
    LOG_LEVEL_WARN,
    LOG_LEVEL_ERROR,
    LOG_LEVEL_NONE
} LogLevel_E;

/**
 * @brief 日志逻辑通道 ID。
 */
typedef int8_t LogChannelID_t;

/**
 * @brief 获取时间戳回调函数。
 *
 * @param[in] ctx 用户自定义上下文指针。
 * @return 当前时间戳。
 */
typedef uint32_t (*LoggerTimestamp_Func)(void *ctx);

/**
 * @brief Logger 全局配置。
 */
typedef struct
{
    /** @brief 日志最低输出等级。 */
    LogLevel_E level;

    /** @brief 时间戳获取回调，可为 NULL。 */
    LoggerTimestamp_Func timestamp;

    /** @brief 传递给 timestamp 的用户上下文。 */
    void *timestamp_ctx;
} LoggerConfig_T;

/**
 * @brief Logger 运行时对象。
 */
typedef struct{
    LoggerPortType *channels[LOG_MAX_CHANNELS];     /** @brief 已注册的输出端口。 */
    uint8_t channel_count;                          /** @brief 已注册通道数量。 */
    LogChannelID_t default_channel;                 /** @brief 默认输出通道。 */
    LoggerConfig_T* config;                         /** @brief Logger 配置。 */
    LoggerPortType* port;                           /** @brief Logger port配置。 */
    uint8_t initialized;                            /** @brief Logger 是否已经初始化。 */
} LoggerType;


void Logger_Init(LoggerType* logger, const LoggerPortConfigType* port_cfg, const LoggerConfig_T* config);
LogChannelID_t Logger_RegisterChannel(LoggerType *logger, LoggerPortType *port);
void Logger_SetDefaultChannel(LoggerType *logger, LogChannelID_t channel);
LoggerPortType *Logger_GetChannel(LoggerType *logger, LogChannelID_t channel);
void Logger_SetDefaultLogger(LoggerType *logger);
LoggerType *Logger_GetDefaultLogger(void);

void Logger_Output(LoggerType *logger, LogChannelID_t channel, LogLevel_E level, const char *file, int line, const char *fmt, ...);
void Logger_DefaultOutput(LogChannelID_t channel, LogLevel_E level, const char *file, int line, const char *fmt, ...);
LoggerPortStatus_E Logger_WriteRaw(LoggerType *logger, LogChannelID_t channel, const uint8_t *data, uint16_t len, uint16_t *written);
void Logger_PlotText(LoggerType *logger, LogChannelID_t channel, const float *data, uint16_t count, char separator, const char *terminator);
void Logger_PlotJustFloat(LoggerType *logger, LogChannelID_t channel, const float *data, uint16_t count);



/** @brief 输出 DEBUG 级日志到默认通道。 */
#define LOG_D(fmt, ...) Logger_DefaultOutput(-1, LOG_LEVEL_DEBUG, __FILE__, __LINE__, fmt, ##__VA_ARGS__)
/** @brief 输出 INFO 级日志到默认通道。 */
#define LOG_I(fmt, ...) Logger_DefaultOutput(-1, LOG_LEVEL_INFO, __FILE__, __LINE__, fmt, ##__VA_ARGS__)
/** @brief 输出 WARN 级日志到默认通道。 */
#define LOG_W(fmt, ...) Logger_DefaultOutput(-1, LOG_LEVEL_WARN, __FILE__, __LINE__, fmt, ##__VA_ARGS__)
/** @brief 输出 ERROR 级日志到默认通道。 */
#define LOG_E(fmt, ...) Logger_DefaultOutput(-1, LOG_LEVEL_ERROR, __FILE__, __LINE__, fmt, ##__VA_ARGS__)

/** @brief 输出 DEBUG 级日志到指定通道。 */
#define LOG_TO_D(ch, fmt, ...) Logger_DefaultOutput((ch), LOG_LEVEL_DEBUG, __FILE__, __LINE__, fmt, ##__VA_ARGS__)
/** @brief 输出 INFO 级日志到指定通道。 */
#define LOG_TO_I(ch, fmt, ...) Logger_DefaultOutput((ch), LOG_LEVEL_INFO, __FILE__, __LINE__, fmt, ##__VA_ARGS__)
/** @brief 输出 WARN 级日志到指定通道。 */
#define LOG_TO_W(ch, fmt, ...) Logger_DefaultOutput((ch), LOG_LEVEL_WARN, __FILE__, __LINE__, fmt, ##__VA_ARGS__)
/** @brief 输出 ERROR 级日志到指定通道。 */
#define LOG_TO_E(ch, fmt, ...) Logger_DefaultOutput((ch), LOG_LEVEL_ERROR, __FILE__, __LINE__, fmt, ##__VA_ARGS__)




#ifdef __cplusplus
}
#endif

#endif /* LOGGER_H */
