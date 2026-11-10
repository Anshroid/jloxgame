from collections.abc import Callable, Coroutine
from typing import Any

type AsyncCallable[**Params, ReturnType] = Callable[Params, Coroutine[Any, Any, ReturnType]]
type Serializable = str | int | float | bool | list[Serializable] | tuple[Serializable] | dict[str, Serializable]