"""Configuration management"""

import json
import os
import pandas as pd
from pathlib import Path
from typing import Dict, Any, List, Optional


DEFAULT_API_KEY_ENV = 'api_key_env'


def api_key_env_name(model_config: Dict[str, Any]) -> str:
    """Name of the environment variable holding this model's API key.

    A model entry may set ``"api_key_env": "OPENROUTER_API_KEY"`` to read its
    key from that variable. Without it, the literal variable ``api_key_env``
    is used, as before.
    """
    return model_config.get('api_key_env') or DEFAULT_API_KEY_ENV


def resolve_api_key(model_config: Dict[str, Any]) -> Optional[str]:
    """Return the API key for a model entry, or None when it is not set."""
    return os.getenv(api_key_env_name(model_config))


class Config:
    """Configuration manager for the benchmark"""
    
    def __init__(self, models_config_path):
        """
        Initialize configuration
        
        Args:
            models_config_path: Path to models configuration JSON file
        """
        self.models_config_path = Path(models_config_path)
        self.models = self._load_models_config()
    
    def _load_models_config(self) -> Dict[str, Dict[str, Any]]:
        """Load models configuration from JSON file"""
        if not self.models_config_path.exists():
            raise FileNotFoundError(f"Models config not found: {self.models_config_path}")
        
        with open(self.models_config_path, 'r', encoding='utf-8') as f:
            return json.load(f)
    
    def get_model_config(self, model_name: str) -> Dict[str, Any]:
        """
        Get configuration for a specific model
        
        Args:
            model_name: Name of the model
            
        Returns:
            Model configuration dictionary
        """
        if model_name not in self.models:
            available = ', '.join(self.models.keys())
            raise ValueError(
                f"Model '{model_name}' not found in config. "
                f"Available models: {available}"
            )
        
        return self.models[model_name]
    
    def list_available_models(self) -> List[str]:
        """Get list of available model names"""
        return list(self.models.keys())
    
    def validate_model_config(self, model_name: str) -> bool:
        """
        Validate that a model configuration is complete and API key is available
        
        Args:
            model_name: Name of the model to validate
            
        Returns:
            True if valid, raises exception otherwise
        """
        config = self.get_model_config(model_name)
        
        # Check required fields
        required_fields = ['endpoint', 'model_name']
        for field in required_fields:
            if field not in config:
                raise ValueError(
                    f"Model '{model_name}' config missing required field: {field}"
                )
        
        key_env = config.get('api_key_env')
        if key_env is not None and not (isinstance(key_env, str) and key_env):
            raise ValueError(
                f"Model '{model_name}': api_key_env must be a non-empty variable name"
            )
        if not isinstance(config.get('verify_ssl', True), bool):
            raise ValueError(f"Model '{model_name}': verify_ssl must be true or false")

        # Check if API key is available in environment
        if not resolve_api_key(config):
            raise ValueError(
                f"API key for model '{model_name}' not found in environment "
                f"variable: {api_key_env_name(config)}. "
                f"Please set it before running the benchmark."
            )
        
        return True
