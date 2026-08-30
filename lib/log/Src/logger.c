#include "logger.h"

#include <stdarg.h>
#include <stdio.h>
#include <string.h>

static LoggerType *g_default_logger = NULL;

/**
 * @brief 从源文件完整路径中提取纯文件名。
 *
 * @param[in] path 文件完整路径。
 * @return 文件名字符串；传入 NULL 时返回 "?"。
 */
static const char *logger_filename(const char *path)
{
    const char *slash;
    const char *backslash;
    const char *last;

    if (path == NULL)
    {
        return "?";
    }

    slash = strrchr(path, '/');
    backslash = strrchr(path, '\\');

    if (slash == NULL)
    {
        last = backslash;
    }
    else if (backslash == NULL)
    {
        last = slash;
    }
    else
    {
        last = (slash > backslash) ? slash : backslash;
    }

    return (last == NULL) ? path : (last + 1);
}

/**
 * @brief 获取指定日志等级对应的文本。
 *
 * @param[in] level 日志等级。
 * @return 等级文本。
 */
static const char *logger_level_text(LogLevel_E level)
{
    switch (level)
    {
        case LOG_LEVEL_DEBUG: return "[Debug]";
        case LOG_LEVEL_INFO:  return "[Info]";
        case LOG_LEVEL_WARN:  return "[Warn]";
        case LOG_LEVEL_ERROR: return "[Error]";
        default:              return "[?]";
    }
}

/**
 * @brief 解析逻辑通道并获得对应 Port。
 *
 * @param[in] logger Logger 实例。
 * @param[in] channel 通道 ID；负值使用默认通道。
 * @return 对应 Port；无效时返回 NULL。
 */
static LoggerPortType *logger_resolve_port(LoggerType *logger, LogChannelID_t channel)
{
    LogChannelID_t resolved;

    if ((logger == NULL) || (logger->initialized == 0U))
    {
        return NULL;
    }

    resolved = (channel < 0) ? logger->default_channel : channel;

    if ((resolved < 0) || ((uint8_t)resolved >= logger->channel_count))
    {
        return NULL;
    }

    return logger->channels[(uint8_t)resolved];
}

/**
 * @brief 使用 va_list 组装一条完整日志并送入 Port。
 *
 * @param[in,out] logger Logger 实例。
 * @param[in] port 日志目标 Port。
 * @param[in] level 日志等级。
 * @param[in] file 源文件路径。
 * @param[in] line 源代码行号。
 * @param[in] fmt printf 风格格式字符串。
 * @param[in] args 格式化参数列表。
 */
static void logger_voutput(LoggerType *logger,
                LoggerPortType *port,
                LogLevel_E level,
                const char *file,
                int line,
                const char *fmt,
                va_list args)
{
    char buffer[LOG_MAX_LEN];
    int header_len;
    int body_len;
    uint16_t total_len;
    uint32_t timestamp = 0U;

    if ((logger == NULL) || (port == NULL) || (fmt == NULL))
    {
        return;
    }

    if (logger->config->timestamp != NULL)
    {
        timestamp = logger->config->timestamp(logger->config->timestamp_ctx);
    }

    header_len = snprintf(buffer,
                          sizeof(buffer),
                          "[%lu][%s][%s:%d] ",
                          (unsigned long)timestamp,
                          logger_level_text(level),
                          logger_filename(file),
                          line);
    if (header_len < 0)
    {
        return;
    }

    if (header_len >= sizeof(buffer))
    {
        header_len = (int)sizeof(buffer) - 1;
    }

    body_len = vsnprintf(buffer + header_len,
                         sizeof(buffer) - header_len,
                         fmt,
                         args);
    if (body_len < 0)
    {
        return;
    }

    if (body_len >= (sizeof(buffer) - header_len))
    {
        total_len = sizeof(buffer) - 1U;
    }
    else
    {
        total_len = header_len + body_len;
    }

    (void)LoggerPort_Write(port, (const uint8_t *)buffer, total_len, NULL);
}

/**
 * @brief 初始化 Logger 实例。
 *
 * @param[out] logger Logger 运行时对象。
 * @param[in]  port_cfg Logger port配置。
 * @param[in]  config Logger 配置，可为 NULL。
 */
void Logger_Init(LoggerType* logger, const LoggerPortConfigType* port_cfg, const LoggerConfig_T* config)
{
    uint8_t i;

    if (logger == NULL)
    {
        return;
    }

    logger->default_channel = -1;
    logger->config->level = LOG_LEVEL_DEBUG;
    logger->config->timestamp = NULL;
    logger->config->timestamp_ctx = NULL;

    if (config != NULL)
    {
        memcpy(logger->config, config, sizeof(logger->config));
    }

    for (i = 0U; i < LOG_MAX_CHANNELS; ++i)
    {
        logger->channels[i] = NULL;
    }

    logger->initialized = 1U;


    LoggerPort_Init(logger->port, port_cfg);
    Logger_RegisterChannel(logger, logger->port);
    Logger_SetDefaultLogger(logger);
}

/**
 * @brief 注册一个日志输出通道。
 *
 * @param[in,out] logger Logger 实例。
 * @param[in] port 已初始化的日志 Port。
 * @return 分配的通道 ID；失败时返回 -1。
 */
LogChannelID_t Logger_RegisterChannel(LoggerType *logger, LoggerPortType *port)
{
    LogChannelID_t id;

    if ((logger == NULL) || (port == NULL) ||
        (logger->initialized == 0U) || !port->initialized ||
        (logger->channel_count >= LOG_MAX_CHANNELS))
    {
        return -1;
    }

    id = (LogChannelID_t)logger->channel_count;
    logger->channels[(uint8_t)id] = port;
    ++logger->channel_count;

    if (logger->default_channel < 0)
    {
        logger->default_channel = id;
    }

    return id;
}

/**
 * @brief 设置 Logger 默认输出通道。
 *
 * @param[in,out] logger Logger 实例。
 * @param[in] channel 已注册的通道 ID。
 */
void Logger_SetDefaultChannel(LoggerType *logger, LogChannelID_t channel)
{
    if ((logger == NULL) || (logger->initialized == 0U))
    {
        return;
    }

    if ((channel >= 0) && ((uint8_t)channel < logger->channel_count))
    {
        logger->default_channel = channel;
    }
}

/**
 * @brief 获取指定逻辑通道对应的 Port。
 *
 * @param[in] logger Logger 实例。
 * @param[in] channel 通道 ID；负值使用默认通道。
 * @return 对应 Port；无效时返回 NULL。
 */
LoggerPortType *Logger_GetChannel(LoggerType *logger, LogChannelID_t channel)
{
    return logger_resolve_port(logger, channel);
}

/**
 * @brief 设置全局默认 Logger 实例。
 *
 * @param[in] logger Logger 实例，可为 NULL。
 */
void Logger_SetDefaultLogger(LoggerType *logger)
{
    g_default_logger = logger;
}

/**
 * @brief 获取全局默认 Logger 实例。
 *
 * @return 当前默认 Logger；不存在时返回 NULL。
 */
LoggerType *Logger_GetDefaultLogger(void)
{
    return g_default_logger;
}

/**
 * @brief 向指定通道输出一条格式化日志。
 *
 * @param[in,out] logger Logger 实例。
 * @param[in] channel 通道 ID；负值使用默认通道。
 * @param[in] level 日志等级。
 * @param[in] file 源文件路径。
 * @param[in] line 源代码行号。
 * @param[in] fmt printf 风格格式字符串。
 * @param[in] ... 格式化参数。
 */
void Logger_Output(LoggerType *logger,
                   LogChannelID_t channel,
                   LogLevel_E level,
                   const char *file,
                   int line,
                   const char *fmt, ...)
{
    LoggerPortType *port;
    va_list args;

    if ((logger == NULL) || (logger->initialized == 0U) ||
        (fmt == NULL))
    {
        return;
    }

    if (level < logger->config->level)
    {
        return;
    }

    if (level >= LOG_LEVEL_NONE)
    {
        return;
    }

    port = logger_resolve_port(logger, channel);
    if (port == NULL)
    {
        return;
    }

    va_start(args, fmt);
    logger_voutput(logger, port, level, file, line, fmt, args);
    va_end(args);
}

/**
 * @brief 通过全局默认 Logger 输出一条格式化日志。
 *
 * @param[in] channel 通道 ID；负值使用默认通道。
 * @param[in] level 日志等级。
 * @param[in] file 源文件路径。
 * @param[in] line 源代码行号。
 * @param[in] fmt printf 风格格式字符串。
 * @param[in] ... 格式化参数。
 */
void Logger_DefaultOutput(LogChannelID_t channel,
                          LogLevel_E level,
                          const char *file,
                          int line,
                          const char *fmt, ...)
{
    LoggerPortType *port;
    va_list args;

    if ((g_default_logger == NULL) ||
        (g_default_logger->initialized == 0U) ||
        (fmt == NULL))
    {
        return;
    }

    if (level < g_default_logger->config->level)
    {
        return;
    }

    if (level >= LOG_LEVEL_NONE)
    {
        return;
    }

    port = logger_resolve_port(g_default_logger, channel);
    if (port == NULL)
    {
        return;
    }

    va_start(args, fmt);
    logger_voutput(g_default_logger, port, level, file, line, fmt, args);
    va_end(args);
}

/**
 * @brief 向指定通道写入原始数据。
 *
 * @param[in,out] logger Logger 实例。
 * @param[in] channel 通道 ID；负值使用默认通道。
 * @param[in] data 数据缓冲区。
 * @param[in] len 数据长度。
 * @param[out] written 实际写入长度，可为 NULL。
 * @return Port 写入状态。
 */
LoggerPortStatus_E Logger_WriteRaw(LoggerType *logger,
                        LogChannelID_t channel,
                        const uint8_t *data,
                        uint16_t len,
                        uint16_t *written)
{
    LoggerPortType *port;

    if (written != NULL)
    {
        *written = 0U;
    }

    if ((logger == NULL) || (data == NULL) ||
        (logger->initialized == 0U))
    {
        return LOGGER_PORT_ERR_NULL;
    }

    port = logger_resolve_port(logger, channel);
    if (port == NULL)
    {
        return LOGGER_PORT_ERR_NOT_INIT;
    }

    return LoggerPort_Write(port, data, len, written);
}

/**
 * @brief 输出文本波形数据。
 *
 * @param[in,out] logger Logger 实例。
 * @param[in] channel 通道 ID；负值使用默认通道。
 * @param[in] data 浮点数据数组。
 * @param[in] count 数据个数。
 * @param[in] separator 数据之间的分隔字符。
 * @param[in] terminator 数据末尾字符串，可为 NULL。
 */
void Logger_PlotText(LoggerType *logger,
        LogChannelID_t channel,
        const float *data,
        uint16_t count,
        char separator,
        const char *terminator)
{
    char buffer[LOG_MAX_LEN];
    uint16_t offset = 0U;
    uint16_t i;

    if ((logger == NULL) || (data == NULL) || (count == 0U))
    {
        return;
    }

    for (i = 0U; i < count; ++i)
    {
        int ret;

        if (offset >= sizeof(buffer))
        {
            break;
        }

        ret = snprintf(buffer + offset,
                       sizeof(buffer) - offset,
                       "%0.3f",
                       (double)data[i]);
        if (ret < 0)
        {
            return;
        }

        if (ret >= (sizeof(buffer) - offset))
        {
            offset = sizeof(buffer) - 1U;
            break;
        }

        offset += ret;

        if ((i + 1U < count) && (separator != '\0'))
        {
            if (offset + 1U >= sizeof(buffer))
            {
                break;
            }

            buffer[offset++] = (char)separator;
            buffer[offset] = '\0';
        }
    }

    if (terminator != NULL)
    {
        uint16_t remaining = sizeof(buffer) - 1U - offset;
        uint16_t term_len = strlen(terminator);

        if (term_len > remaining)
        {
            term_len = remaining;
        }

        memcpy(buffer + offset, terminator, term_len);
        offset += term_len;
    }

    Logger_WriteRaw(logger, channel, (const uint8_t *)buffer, offset, NULL);
}

/**
 * @brief 输出 VOFA+ JustFloat 二进制波形数据。
 *
 * @param[in,out] logger Logger 实例。
 * @param[in] channel 通道 ID；负值使用默认通道。
 * @param[in] data 浮点数据数组。
 * @param[in] count 浮点数据个数。
 */
void Logger_PlotJustFloat(LoggerType *logger, LogChannelID_t channel, const float *data, uint16_t count)
{
    uint8_t frame[(LOG_PLOT_MAX_POINTS * sizeof(float)) + 4U];
    uint16_t data_bytes;

    if ((logger == NULL) || (data == NULL) ||
        (count == 0U) || (count > LOG_PLOT_MAX_POINTS))
    {
        return;
    }

    data_bytes = count * sizeof(float);

    memcpy(frame, data, data_bytes);

    frame[data_bytes + 0U] = 0x00U;
    frame[data_bytes + 1U] = 0x00U;
    frame[data_bytes + 2U] = 0x80U;
    frame[data_bytes + 3U] = 0x7FU;

    Logger_WriteRaw(logger, channel, frame, data_bytes + 4U, NULL);
}
